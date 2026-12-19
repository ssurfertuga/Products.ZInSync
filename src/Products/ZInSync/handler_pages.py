"""The Handlers tab: types found here, and handlers for those whose product brings none (DESIGN.md, section 3.6)."""

import copy
import time
from urllib.parse import urlencode

from AccessControl import ClassSecurityInfo
from AccessControl import getSecurityManager
from AccessControl.class_init import InitializeClass
from App.special_dtml import DTMLFile
from ZPublisher import zpublish

from Products.ZInSync import client
from Products.ZInSync import described
from Products.ZInSync import handlers
from Products.ZInSync import permissions
from Products.ZInSync.transfer import NoBaseFolder

MAX_OFFERS = 200
WORDS = {described.ALWAYS: "Always copy", described.NEW: "Only when the object is new", described.NEVER: "Never copy"}


def _string(value):
	return value.strip() if isinstance(value, str) else ""


class HandlerPages:
	security = ClassSecurityInfo()
	security.declarePrivate(
		"own_handlers", "handler_descriptions", "receive_handlers", "_save_handler", "_described_type", "_handlers", "_handler", "_handler_row", "_from_form", "_offer",
	)

	_handlers_page = DTMLFile("www/handlers", globals())
	_handler_page = DTMLFile("www/handler", globals())

	def own_handlers(self):
		self._upgrade()
		return {name: described.DescribedHandler(saved) for name, saved in self._own_handlers.items()}

	def handler_descriptions(self):
		self._upgrade()
		return [self._described_type(saved) for saved in self._own_handlers.values()]

	def _described_type(self, saved):
		return {name: copy.deepcopy(saved[name]) for name in ("class", "type", "folder", "values", "texts", "inner")}

	def receive_handlers(self, peer, raw):
		"""Handlers made on another server wait here until someone looks at them and saves them."""
		if not isinstance(raw, list) or len(raw) > MAX_OFFERS:
			raise ValueError("no list of handlers")
		self._upgrade()
		counts = {"new": 0, "same": 0}
		for item in raw:
			offered = described.clean(item)
			name = offered["class"]
			own = self._own_handlers.get(name)
			number = f"{peer.id} {name}"
			if name in handlers.registry() or own is not None and self._described_type(own) == offered:
				counts["same"] += 1
				self._offers.pop(number, None)
				continue
			if number not in self._offers and sum(1 for n in self._offers if n.startswith(f"{peer.id} ")) >= MAX_OFFERS:
				raise ValueError("too many handlers are waiting there: look at those first")
			self._offers[number] = {"server": peer.title, "time": time.time(), "handler": offered}
			counts["new"] += 1
		return counts

	def _save_handler(self, description):
		self._own_handlers[description["class"]] = {**description, "time": time.time(), "user": getSecurityManager().getUser().getUserName()}
		for number in [n for n, offer in self._offers.items() if offer["handler"] == description]:
			del self._offers[number]

	# The list

	@security.protected(permissions.MANAGE_HANDLERS)
	@zpublish
	def manage_handlers(self, REQUEST):
		"""The types of objects found here and their handlers."""
		return self._handlers(REQUEST)

	@handlers.in_context
	def _handlers(self, REQUEST, page_message="", page_error=""):
		self._upgrade()
		try:
			found, complete = described.survey(self.base(), int(self.max_objects), bool(self.connections))
		except NoBaseFolder as exc:
			found, complete, page_error = [], True, self._say(exc)
		seen = {row["class"] for row in found}
		found += [{"class": name, "type": saved["type"] or name, "count": 0, "example": ""} for name, saved in self._own_handlers.items() if name not in seen]
		rows = [self._handler_row(row) for row in found]
		rows.sort(key=lambda row: (row["h_order"], row["h_type"].lower()))
		servers = [{"p_id": p.id, "p_title": p.title} for p in self._peers.values() if p.address and p.enabled]
		offers = [{
			"o_type": offer["handler"]["type"] or offer["handler"]["class"], "o_class": offer["handler"]["class"], "o_server": offer["server"], "o_id": number,
			"o_link": f"{self.absolute_url()}/manage_handler?{urlencode({'offer': number})}",
		} for number, offer in self._offers.items()]
		return self._page(
			"_handlers_page", REQUEST, "Handlers", page_message=page_message, page_error=page_error, types=rows, complete=complete, servers=servers, offers=offers,
			any_own=bool(len(self._own_handlers)), missing=sum(1 for row in rows if row["h_order"] == 0),
		)

	def _handler_row(self, row):
		name = row["class"]
		result = {"h_type": row["type"], "h_class": name, "h_count": row["count"], "h_example": row["example"], "h_make": "", "h_change": "", "h_own": False}
		link = f"{self.absolute_url()}/manage_handler?{urlencode({'type': name})}"
		present = handlers.registry().get(name)
		if present is not None:
			inside = type(present).__module__.startswith("Products.ZInSync.")
			return {**result, "h_order": 3, "h_state": "Comes with ZInSync" if inside else "Comes with its product", "h_own": name in self._own_handlers}
		if name in self._own_handlers:
			return {**result, "h_order": 1, "h_state": "Made here", "h_change": link, "h_own": True}
		try:
			described.known_class(name)
		except ValueError as exc:
			return {**result, "h_order": 2, "h_state": str(exc)}
		return {**result, "h_order": 0, "h_state": "None", "h_make": link}

	# One handler

	@security.protected(permissions.MANAGE_HANDLERS)
	@zpublish
	def manage_handler(self, REQUEST, type="", offer=""):
		"""Make, change or accept the handler of one type."""
		self._upgrade()
		try:
			name, present, server = self._offer(_string(type), _string(offer))
			return self._handler(REQUEST, name, present, offer=_string(offer), server=server)
		except ValueError as exc:
			return self._handlers(REQUEST, page_error=self._say(exc))

	def _offer(self, name, number):
		"""(class name, description to start from, name of the server that sent it)."""
		if number:
			offer = self._offers.get(number)
			if offer is None:
				raise ValueError("this handler doesn't wait here any more")
			return offer["handler"]["class"], offer["handler"], offer["server"]
		saved = self._own_handlers.get(name)
		return name, self._described_type(saved) if saved is not None else None, ""

	@handlers.in_context
	def _handler(self, REQUEST, name, present, offer="", server="", page_message="", page_error="", problems=(), missing=(), tried=0):
		cls = described.known_class(name)
		found = described.samples(self.base(), name, int(self.max_objects), bool(self.connections))
		rows, inner, _ = described.look(name, found, present)
		return self._page(
			"_handler_page", REQUEST, "Handlers", page_message=page_message, page_error=page_error, t_class=name, t_type=str(cls.meta_type).strip(), t_count=len(found),
			t_saved=name in self._own_handlers, t_offer=offer, t_server=server, t_inner=", ".join(inner), problems=[{"x_text": p} for p in problems], missing=", ".join(missing), tried=tried,
			values=[{
				"v_name": row["name"], "v_kind": row["kind"] or "not in the objects here", "v_example": row["example"], "v_problem": row["problem"], "v_text": row["text"],
				"v_can_text": row["kind"] in ("", "text"),
				"v_choices": [{"c_value": value, "c_word": word, "c_chosen": value == row["choice"]} for value, word in WORDS.items() if not row["problem"] or value == described.NEVER],
			} for row in rows],
		)

	def _from_form(self, REQUEST, name, present):
		"""The description entered in the form, and the objects to try it with."""
		cls = described.known_class(name)
		found = described.samples(self.base(), name, int(self.max_objects), bool(self.connections))
		rows, inner, folder = described.look(name, found, present)
		values, texts = {}, []
		for row in rows:
			choice = REQUEST.form.get(f"value_{row['name']}", row["choice"])
			values[row["name"]] = choice if choice in described.CHOICES else row["choice"]
			if REQUEST.form.get(f"text_{row['name']}"):
				texts.append(row["name"])
		return described.clean({"class": name, "type": str(cls.meta_type).strip(), "folder": folder, "values": values, "texts": texts, "inner": inner}), found

	@security.protected(permissions.MANAGE_HANDLERS)
	@zpublish(methods="POST")
	def manage_saveHandler(self, REQUEST, type="", offer="", only_try="", accept_missing=""):
		"""Try a handler with the objects here, and save it if their copies are equal."""
		self._check_form(REQUEST)
		self._upgrade()
		name, number = _string(type), _string(offer)
		try:
			name, present, server = self._offer(name, number)
			return self._tried(REQUEST, name, present, number, server, bool(only_try), bool(accept_missing))
		except ValueError as exc:
			return self._handlers(REQUEST, page_error=self._say(exc) + " Nothing was saved.")

	security.declarePrivate("_tried")

	@handlers.in_context
	def _tried(self, REQUEST, name, present, number, server, only_try, accept_missing):
		description, found = self._from_form(REQUEST, name, present)
		problems, missing = described.trial(description, found)
		values = {"offer": number, "server": server, "problems": problems, "missing": missing, "tried": len(found)}
		if problems:
			return self._handler(REQUEST, name, description, page_error="The test copies are not equal to the originals. Nothing was saved.", **values)
		if only_try:
			message = f"Tried with {len(found)} objects: every copy is equal to its original. Nothing was saved yet." if found else "There is no object of this type here to try it with."
			return self._handler(REQUEST, name, description, page_message=message, **values)
		if missing and not accept_missing:
			return self._handler(REQUEST, name, description, page_error="Read the note about new copies below, then save again. Nothing was saved.", **values)
		self._save_handler(description)
		if number:
			self._offers.pop(number, None)
		tried = f"Tried with {len(found)} objects." if found else "There is no object of this type here, so it could not be tried."
		return self._handlers(REQUEST, page_message=f"Handler for {description['type']} saved. {tried} The other server needs the same one.")

	@security.protected(permissions.MANAGE_HANDLERS)
	@zpublish(methods="POST")
	def manage_deleteHandler(self, REQUEST, type="", confirm=""):
		"""Remove a handler made here. The objects stay."""
		self._check_form(REQUEST)
		self._upgrade()
		name = _string(type)
		if name not in self._own_handlers:
			return self._handlers(REQUEST, page_error="There is no such handler here.")
		if not confirm:
			return self._handlers(REQUEST, page_error="Tick the box to confirm the removal. Nothing was removed.")
		title = self._own_handlers[name]["type"] or name
		del self._own_handlers[name]
		return self._handlers(REQUEST, page_message=f"Handler for {title} removed.")

	# Between servers

	@security.protected(permissions.MANAGE_HANDLERS)
	@zpublish(methods="POST")
	def manage_sendHandlers(self, REQUEST, server=""):
		"""Send the handlers made here to another server, where someone must accept them."""
		self._check_form(REQUEST)
		try:
			peer = self.peer(_string(server))
			answer = self.ask(peer, "offer", {"handlers": self.handler_descriptions()})
		except (client.PeerError, ValueError) as exc:
			return self._handlers(REQUEST, page_error=self._say(exc))
		new, same = (answer.get(n) if type(answer.get(n)) is int else 0 for n in ("new", "same"))
		return self._handlers(REQUEST, page_message=f"Sent to {peer.title}: {new} wait there in the Handlers tab until someone saves them, {same} are known there already.")

	@security.protected(permissions.MANAGE_HANDLERS)
	@zpublish(methods="POST")
	def manage_getHandlers(self, REQUEST, server=""):
		"""Get the handlers made on another server. They wait here until they are saved."""
		self._check_form(REQUEST)
		try:
			peer = self.peer(_string(server))
			counts = self.receive_handlers(peer, self.ask(peer, "handlers", {}).get("handlers"))
		except (client.PeerError, ValueError) as exc:
			return self._handlers(REQUEST, page_error=self._say(exc))
		return self._handlers(REQUEST, page_message=f"From {peer.title}: {counts['new']} wait below until you save them, {counts['same']} are known here already.")

	@security.protected(permissions.MANAGE_HANDLERS)
	@zpublish(methods="POST")
	def manage_refuseHandler(self, REQUEST, offer=""):
		"""Drop a handler another server sent."""
		self._check_form(REQUEST)
		self._upgrade()
		self._offers.pop(_string(offer), None)
		return self._handlers(REQUEST, page_message="Refused. Nothing was saved.")


InitializeClass(HandlerPages)
