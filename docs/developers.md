# ZInSync for developers

## From Python Scripts and DTML

The methods can't be called from the web. They need the same permissions as the pages: *ZInSync: Compare* for `compare`, *ZInSync: Transfer* for the others.

```python
z = context.zinsync

for row in z.compare("Production", "news"):
	print(row["path"], row["status"])

plan = z.plan("Production", ["news/item"], direction="push")
result = z.run(plan)
```

| Method | Result |
|---|---|
| `compare(server, path="", deep=True, same=False)` | List of `{path, status, type, note}` of what differs; `same=True`: also what is equal |
| `plan(server, paths, direction="push", mode="update")` | What copying would change. Changes nothing |
| `plan_roles(paths, server="", roles=("Owner",), users=())` | What removing local roles from these objects, and everything in them, would change. `server` empty: here. `users` empty: of every user |
| `plan_undo(entry)` | The same for undoing entry number `entry` of the history |
| `run(plan, delete=False, overwrite=False)` | Makes the changes: `{state, changes, entry}` |

- `plan` also takes `complete=("news/thing",)`: paths to copy completely, for types without a handler (see the guide).
- `server` is the name in the *Servers* tab. `direction`: `push` or `pull`. `mode`: `update`, `replace` or `self`.
- A plan is `{id, changes, skipped, deletes, overwrites, needs_approval}`. **Look at `skipped`:** those objects are not copied, and `run` doesn't complain about them.
- `run` raises an error unless the changes are made. It refuses a plan that deletes or overwrites unless `delete=True` or `overwrite=True` is given.
- `state` is `done`, or `waiting` when someone on the other server must approve.
- A push is made on the other server at once. If the script fails afterwards, the push stays.

Remove the local role *Owner* from a folder and everything in it, on this server:

```python
z = context.zinsync
z.run(z.plan_roles("news"))
```

`status` is one of `same`, `changed-here`, `changed-there`, `conflict`, `different`, `only-here`, `only-there`, `other-type`, `unknown`, `no-access`, `not-compared`.

## Types of your own product

Administrators can make a simple handler in the *Handlers* tab, but the author knows best which values matter. With a handler in your package nobody has to think about it,
and it is used before any made by hand. A handler describes one or more classes:

```python
from Products.ZInSync.handlers import TypeHandler


class ThingHandler(TypeHandler):
	classes = ("Products.Thing.thing.Thing",)
	labels = {"title": "title", "_text": "source"}
	ignored = ("_compiled",)
	text = ("source",)
	change_permission = "Change Things"

	def create(self, cls, id):
		return cls(id)

	def rebuild(self, obj, extra, data):
		obj._compile()
```

Register it in your package:

```toml
[project.entry-points."zinsync.types"]
thing = "Products.Thing.zinsync:ThingHandler"
```

| Name | Meaning |
|---|---|
| `classes` | Full class names |
| `labels` | Attribute and the name people see. A name with *password*, *secret*, *key* or *token* hides the value |
| `ignored` | Attributes that are derived from others: never compared, copied or kept |
| `own` | Attributes that belong to one server, such as keys, logs and caches. Never compared or copied. An update leaves them alone; undoing a deletion brings them back |
| `only_new` | Attributes a new copy starts with. Never compared; an update leaves them alone |
| `inner` | Full names of your classes whose objects are stored as part of this one |
| `text` | Labels shown line by line |
| `folder` | True if it holds other objects |
| `connection` | True if it belongs to one server, like a database connection |
| `change_permission` | Permission needed to update such an object |
| `add_permission` | Permission needed to add such an object, besides Zope's own for adding the type. For types whose content can be code |
| `create(cls, id)` | A new, empty object |
| `rebuild(obj, extra, data)` | Makes the derived attributes after the others are set |
| `extra(obj, state)` | Content that isn't simply an attribute: `{label: value}`, for comparing |
| `pack_extra(obj)` | Further plain values for `rebuild` |
| `extra_label` | What `pack_extra` holds, for people |
| `partly(obj)` | Why this one object can't be compared or copied although its type can, or `""` |
| `left_out(obj)` | Names of values that can't be copied, shown in the comparison and the preview |
| `secret(label)` | True if the value behind this label is never shown |
| `finish(obj, extra)` | Called when all objects of the transfer are in their place, for what needs another object |
| `say_extra(extra)` | What `pack_extra` holds, as a text for the person who approves |
| `advice` | Text in the preview and the result: what to do by hand afterwards |
| `data(obj)` | `(size, chunks of bytes)` of large content, which `rebuild` gets as a file |

- `own` and `only_new` came with ZInSync 1.0.0. To work with 1.0.0rc1 too, name the attributes of `own` also in `ignored`.
- Objects of the classes in `inner` can't bring permission settings, proxy roles or users along.
- `add_permission`, `partly`, `left_out`, `secret`, `finish`, `say_extra` and `advice` came with ZInSync 1.1.0; older versions ignore them.
- **Put every key, password and token of a server in `own`.** What you don't mention is compared and copied.
- Attributes may be text, numbers, bytes, dates, lists, tuples, sets, dictionaries, BTrees, counters (`Length`), blobs, and objects of the classes in `inner`. Anything else stops the copy
  with a message.
- Check what arrives in `extra`: it comes from another server.
- Import ZInSync only in the module with the handler, so that your product works without it.
- Never send compiled code or anything that is executed as it is. `rebuild` must make it with Zope's restrictions: what arrives is not trustworthy.
- Both servers need the handler.
- An attribute you don't mention is still compared, under its own name.
- If a handler can't be loaded, the error is in the event log and its types are compared without it.
