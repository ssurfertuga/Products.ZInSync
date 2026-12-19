# Products.ZInSync: design (2026-12-15)

A Zope product that compares objects between Zope servers and copies them from one to another, through the
ZMI or from code. Place a **ZInSync** object in each Zope, pair the two, and it shows what is the same, what
differs and on which side it changed. Then push or pull what you choose, with a preview and a backup.

Status: all steps of section 13 are built; released as 1.0.0. The product makes no assumptions about any server, hosting or workflow.
The decisions taken are in section 14.

It takes up the idea of ZSyncer (2001–2013, Andy McKay, Paul M. Winkler, Chris Withers and contributors). It is
a new implementation and does not talk to ZSyncer servers.

---

## 1. Version 1 in short

**Does:**
- compare a folder or object with the same path on another Zope, by content
- show a text diff for types that have source text
- push and pull, with a preview of everything that is added, replaced or deleted
- back up what it replaces, and restore it
- work between any number of servers, in the directions each server's administrator allows
- offer the same actions to Python Scripts and DTML

**Does not:**
- sync continuously or by schedule: every transfer is started by a person or by the site's own code
- merge two edits of the same object: it reports the conflict, and a person decides
- transfer anything outside the ZODB (SQL data, files on disk, Python packages, proxy configuration)
- support Plone or CMF, or Zope 4 and older
- convert between Python 2 and Python 3 data

**Requirements:** Zope 6, with a Python version that Zope release supports. Zope 5 is open (section 14).
Both servers need ZInSync. No database, scheduler or extra Python package is required.

---

## 2. Words used

| Word | Meaning |
|---|---|
| Server | A Zope with a ZInSync object |
| Peer | Another server this one is paired with |
| Base | The folder a ZInSync object works in; nothing outside it can be read or changed |
| Fingerprint | A checksum of an object's meaningful content |
| Baseline | The fingerprint remembered for both sides when they were last equal: after a transfer, or when a comparison found them equal |
| Plan | The exact list of changes a transfer will make, fixed before anything is sent |

Paths are always relative to the base, so the two servers may use different folder layouts.

---

## 3. Comparing

### 3.1 By content, not by date

ZSyncer compared modification dates and reported "ok" whenever the destination was newer, so an edit made there
was invisible and was overwritten by the next push. ZInSync compares fingerprints. Dates are shown, never used to decide.

### 3.2 Status

With the baseline, ZInSync can also tell **which side** changed:

| Status | Meaning |
|---|---|
| Same | Equal content |
| Changed here / Changed there | Only that side differs from the baseline |
| Changed on both sides | Conflict: needs an explicit choice |
| Different | Not equal, and no baseline yet (never seen equal) |
| Only here / Only there | Exists on one side |
| Other type | Same id, different type of object |
| Unknown | ZInSync can't compare this type reliably. Never shown as "same" |

### 3.3 The fingerprint

Each supported type has a **type handler** that returns its meaningful content as plain values: for a Python
Script its parameters, body, title, proxy roles and bindings. Added to it for every object: its type, properties,
permission settings and, for folders, the order of their contents. SHA-256 over a fixed, sorted encoding gives the fingerprint.

Left out, because they differ without meaning anything: volatile attributes (`_v_…`, also inside nested
objects), compiled code and Python version marks, HTTP cache tags, WebDAV locks, modification times.
Shown separately and not part of "same": owner and local roles, which refer to users of one server.

A type without a handler gets the generic method: it reads the object's stored state with the same exclusions. Equal
means "same". Not equal means "unknown", because the difference may be unimportant.

The encoding has a version number. Peers with different versions don't compare; they say which one needs an update.

**Tried (Zope 6.4, in memory):** an export imported into another database, and the same objects built
separately, gave equal content for Folder, DTML Method, Python Script, Page Template, File and Z SQL Method, but only after excluding
nested volatile attributes and the File's cache tag. An edited property and an edited permission were each
reported at the right place. A 3 MB file took 0.03 s.

### 3.4 Types in version 1

Folder, Folder (Ordered), BTreeFolder2, DTML Method, DTML Document, Python Script, Page Template, File, Image,
Z SQL Method, External Method (the object only, not its file on disk). Since 1.1.0 ZCatalog and the lexicon of its text indexes: indexes are described by type and settings and made
again there; entries stay where they are, because they are numbers and paths of one database.

Never transferred: user folders, Pluggable Auth included, and Temporary Folders, which exist in the memory of one server. Not by default: ZInSync objects, database connections and mail hosts. They hold
passwords or settings of one server. They take part if the settings of both servers allow it. A ZInSync object then travels without servers, keys and history, and never
the one at work.

### 3.5 Diff

Text types show a line diff; files and images show size, dimensions and checksum; properties and permissions show old and new values.
Values of properties whose name suggests a secret (password, secret, token, key) are masked: only "differs" is shown.

### 3.6 Types without a handler

In this order: the handler of the product; one made in the Handlers tab; a complete copy (4.6).

A handler made in the tab is a **description**: the class, for each attribute *always*, *new* or *never*, which texts are shown line by line, and the classes of the same product whose
objects are part of it. It is data, so it needs no restart and can be sent to the other server, where it waits until someone saves it there.

- Only classes that are already loaded, belong to an installed product and make Zope objects can be described. Users' folders never.
- Inner classes must belong to the same product as the type.
- It is saved only if a copy of each object found, made in memory, has equal content.
- An attribute missing in the description makes the type "unknown" and names it, so nothing is forgotten silently.
- A value that no description can copy is named in the trial, in the comparison and in the preview.
- The fingerprint starts with a mark of what is left out. Two servers with different descriptions see "unknown", not "different". A baseline made with another description isn't used.
- A new object is made by its own constructor if an id is enough for it, so values that are never copied get a fresh start.

---

## 4. Transferring

Push and pull are the same process; only who starts it differs. The receiving server always decides and does the writing.

1. **Select** objects in the comparison.
2. **Plan.** Both sides are compared again. The receiving server checks each change against its own rules (section 5.3) and the
   rights of the account, and notes what is there now. A plan works once and expires 30 minutes after it was last used.
3. **Preview.** The person sees every change, and what is left out and why. Deletions, and changes that would overwrite an edit made
   at the destination, are listed first and each need their own confirmation.
4. **Send.** The objects go into a package (section 4.5) and over in parts. The part size is a setting (default 512 KB), so it fits
   under the usual upload limits of front-end servers. Every part is signed; the whole has a checksum.
5. **Check again.** The receiving server checks the checksum, the size limit, the rules and the rights once more.
6. **Back up** the objects about to be replaced or deleted.
7. **Apply** in **one transaction**. If a destination is no longer what it was in the plan, someone
   edited it meanwhile: nothing is changed and a new comparison is needed.
8. **Verify.** Every new fingerprint must match the source's, or everything is undone. Then the baselines are stored.

### 4.1 Folders: update, replace or only the folder

- **Update (default):** copies the folder and what differs in it, and **keeps objects that exist only on the destination**.
- **Replace:** makes the folder equal to the source, deleting what exists only there. It must be chosen each time.
- **Only the folder itself:** its title, properties, permissions and order, not what is in it.

An object that exists only on the destination is deleted when it is selected itself.

### 4.2 Kept on the destination

Owner and local roles, and the position of a replaced object. In an ordered folder the ids both sides have get the order of the source;
the others stay behind them. A new object belongs to the account that makes the change (section 5.2); the local role *Owner* that Zope gives it stays only if the
original has an *Owner*. The package says that with yes or no, without names. An updated object stays the same
database object, so Zope's own history and undo keep working.

Local roles are never copied. They can be **removed**, here or on the other server: an action of its own with the user and the roles to take away, which goes through the same check, approval, history and
undo as a transfer, without a package. Another server can only take roles away, never give any: only an undo gives them back, from the history of the server itself.

### 4.3 When something goes wrong

| What happens | Result |
|---|---|
| Connection lost while sending | Nothing changed; the parts are deleted when the plan expires |
| Error or check fails while applying | The transaction is aborted; nothing changed |
| Answer lost after applying | The sender asks for the plan's state: applied, not applied or still running. It never repeats blindly |
| ZODB write conflict | Zope repeats the request; parts and plan are stored, so this is safe |
| Several peers, one fails | Each peer is its own transfer, reported separately. No claim of all-or-nothing across servers |

### 4.4 Storage

Packages, parts and backups are stored as ZODB blobs, so they work when several Zope processes share a database. Servers without
blob storage get a clear message and can only compare.

Backups: the last 10 transfers per peer by default, with a total size limit; the latest is always kept. Undoing a transfer is itself a planned
transfer, with preview and backup. It brings back owner and local roles too.

### 4.5 Packages instead of Zope exports

The first design sent Zope exports (`.zexp`). Those are Python pickles, and loading a hostile one can run any code. ZInSync doesn't use them.
A package holds for each object its path, the name of its type and its attributes as **plain typed values** in JSON, and file data as bytes. The receiving
server makes a new, empty object of a type **its own handlers name** and fills in the values. Compiled code is never sent: scripts are compiled
on the receiving server with Zope's restrictions.

BTrees, counters, blobs and the inner objects a handler names are written as their contents and built anew at the destination. Links inside one object stay links.

The price: only types with a handler can be copied like this. Anything else is named in the preview or stops the transfer.

### 4.6 Complete copies

The stored records of one object and all it holds, as the database has them. That is a pickle, with the risk named in 4.5, so:

- The receiving server must have allowed it for that peer; for a pull the sending server too, because such a copy has the keys a handler would keep back. Both accounts must be Managers. It is chosen for each object each time.
- It is read by an own unpickler. It finds only classes that are loaded already, and only persistent classes, harmless parts of Zope, and classes of the products whose objects are in the copy.
  No function can be named. The class of the object must be the one the preview showed.
- Scripts in it are compiled anew.
- Refused: links to a folder it is in or to an object beside it, broken objects, and (except in backups) users, connections and ZInSync objects. The receiving server checks what
  arrived once more, also against the types the peer may change. Owners and local roles inside are removed.

Backups of objects that a handler can't copy completely are made the same way. They never leave the server.

---

## 5. Security

Receiving objects is the product's most sensitive action.

### 5.1 Identifying servers

- Each pair shares a random 256-bit key, created by the product and entered once on the other side. No Zope
  password is ever sent or stored.
- Every request is signed (HMAC-SHA256) over operation, sender, time, a random number, body checksum and protocol version. Answers are signed too, bound to that random number. The key itself is never sent.
  Requests more than 5 minutes off are refused, with a message about the clock.
- A copy of a request that was already received is refused. Each Zope process remembers the random numbers for the time a request is valid; processes that share a
  database don't tell each other. A repeated write has no effect anyway, because a plan works once.
- HTTPS with certificate checks is required. Plain HTTP must be allowed per peer and shows a permanent warning. Redirects are not followed.
- Keys can be replaced with a short overlap, and are never shown again after creation.

### 5.2 Rights

Each peer entry names a **local Zope user** that incoming requests act as. Zope's normal permission checks apply to that user,
so a peer can never do more than the administrator of the receiving server gave that account. Nobody without the Manager role can choose an
account that has roles they don't have themselves, and the base is always the folder holding the ZInSync object or one below it.

| Permission | Default role | Allows |
|---|---|---|
| ZInSync: Compare | Manager | Compare and diff |
| ZInSync: Transfer | Manager | Push, pull, restore |
| ZInSync: Manage peers | Manager | Peers, keys, settings |
| ZInSync: Approve | Manager | Approve or refuse waiting transfers |
| ZInSync: Manage handlers | Manager | Make, accept, send and remove handlers |

Whoever can change a peer's key or rights can act as its account, so that needs the roles of that account too.

### 5.3 Rules of the receiving server

A new ZInSync object accepts nothing. Per peer the administrator allows: reading, copying from here, changing, deleting (also needed to replace an
object by another type), and below which paths. The largest transfer is a setting. The sender can't override any of it.

Besides that the local account needs, for each object, the permission it would need by hand: to add that type, to change it, to delete, to change permission
settings, to change proxy roles. An object that has or gets proxy roles can only be changed by an account that has them all: new code would run with them.

A peer can be limited to certain types, for adding, changing and deleting.

**Approval:** a peer's transfers can wait until someone on the receiving server approves them. The data is already there and checked, and stays up to 14 days. The
approver sees the differences as the receiving server finds them, not as the sender describes them. The changes are then made with the rights of the peer's account, not
those of the approver, and everything is checked again.

### 5.4 Checking what is received

- A type is looked up only among the handlers of the receiving server; complete copies have their own rules (4.6). No other name can make Python load anything.
- Attribute names that would replace a method, change its protection, or belong to the database, ownership or local roles, are refused.
- Ids must be valid for Zope; `acl_users` and names starting with an underscore are refused. Nothing inside an excluded object can be named.
- A folder that contains a user folder, a database connection, a mail host, a ZInSync object or a type without handler is not deleted.

**What this does not do:** a peer allowed to write can still send a Python Script or a template, which is code by
purpose. Zope restricts what those may do by their owner. Pair only with servers you trust that far.

Found in the review before 1.1.0, each with a test in `tests/test_attacks.py`:

- No object twice in a package, and no content for deletions and local roles: what the approver sees is what is used.
- Filters of a Topic index are code without protection: only with the role Manager, and shown for approval.
- Every object in a complete copy is checked, not only those the folders list.
- A pickle can call and change whatever it can name. Received complete copies are read by `whole._StrictReader`, which refuses both, except for harmless types. The fast reader is only for backups.
- Properties can't have the names of permissions, proxy roles or other attributes with a leading underscore, unless the class defines them itself.
- Without the role Manager, only the own account can be chosen for another server: roles can differ in every folder.
- A missing base folder is an error, never an empty folder.
- Nothing that protects an object at the destination is removed by an update.
- Each server has its own share of history, backups and waiting handlers.
- Everything another server can make long has a limit in time or number: answers, lists, parts, comparing lines.
- An unexpected error undoes the whole request, because a signed answer would otherwise let Zope store what was half done.

### 5.5 Other

- The network entry point answers unsigned requests with the same short refusal, whatever the path, and limits their size before reading the body.
- ZMI forms are protected against cross-site requests.
- The log never contains keys, masked values or object content.
- Exporting a ZInSync object through the ZMI would include its keys: the documentation and the Peers page say so.

---

## 6. Protocol

HTTPS POST to one entry point, `<ZInSync URL>/rpc`; the operation is a signed header. JSON for questions and answers. Nothing
received is unpickled except complete copies (4.6), and no operation can name a method to call. Protocol version 2 since 1.0.0.

| Operation | Purpose |
|---|---|
| `hello` | Versions of protocol, ZInSync, fingerprint, Zope and Python; what this peer may do |
| `compare` | Fingerprints below a path, whole tree in pages (ZSyncer needed one request per folder) |
| `source` | Text of one object for the diff |
| `roles` | Local roles of some objects and of everything in them |
| `plan` | Check a list of changes; returns what is accepted, what not and why |
| `part` | Receive one part |
| `apply` | Make the changes of a plan whose parts have all arrived. Repeating it returns the first result |
| `state` | State of a plan, asked when an answer was lost |
| `cancel` | Drop a plan and its parts |
| `handlers`, `offer` | Ask for the handlers made there; send those made here, which then wait |
| `export`, `fetch` | Make a package of objects to be pulled, and send a part of it |

---

## 7. ZMI pages

0. **Overview:** servers, last comparisons, what waits, last transfers; each part only with the permission of its tab. The address of the object leads here.
1. **Compare:** choose a peer, browse folders, filter by status (default: only differences), select, then Push or
   Pull. Colour is never the only sign of a status.
2. **Preview:** the plan in words and numbers: "3 updated, 1 added, 2 deleted on *name of peer*".
3. **Result:** per object; links to the log entry and "Restore".
4. **Peers:** add, pair, test the connection, set what is allowed.
5. **Approval:** waiting transfers of other servers with their differences; approve or refuse.
6. **History:** who, when, what, result; restore.
7. **Handlers:** types found, where their handler comes from, making one, sending and accepting.
8. **Settings** and Zope's usual Security tab.

Long transfers run in steps from the page, with progress, so no request stays open for minutes. Pages use
the ZMI's own Bootstrap and load nothing from other hosts. They work by keyboard. ZInSync does not patch tabs into other products' pages, as ZSyncer did.

---

## 8. For developers

Methods for Python Scripts and DTML, each protected by the permissions above:

```python
z = context.zinsync
rows = z.compare("live", "news")                  # list of {path, status, type, note}
plan = z.plan("live", ["news/item"], direction="push")
z.run(plan)                                       # raises if the plan needs a confirmation not given
```

They are not published. `docs/developers.md` describes them and the type handlers.

**Types of other products:** a package registers a handler through the entry point group `zinsync.types`:

```python
from Products.ZInSync.handlers import TypeHandler

class MyTypeHandler(TypeHandler):
	classes = ("Products.My.thing.Thing",)      # full class names; added to the allowed list
	labels = {"title": "title", "_text": "source"}   # attribute -> name shown to people
	ignored = ("_compiled",)                    # derived attributes
	text = ("source",)                          # labels shown as a line diff
```

Attributes a handler doesn't mention are still compared, so one that is forgotten can't hide a difference.

`own` names values of one server, `only_new` values a new copy starts with, `inner` classes whose objects are part of the type.

A handler like this is Python installed by the administrator; through the web only descriptions can be made (3.6). One that fails makes its type "unknown" and is logged, without breaking the comparison.

---

## 9. Package

```
Products.ZInSync/
	pyproject.toml, README.md, CHANGES.md, DESIGN.md
	src/Products/ZInSync/
		__init__.py          registration
		zinsync.py           the object: settings, developer methods
		zmi.py               ZMI pages
		rpc.py               entry point for peers
		client.py            requests to peers
		signing.py           signatures
		compare.py           status, baselines
		peers.py             paired servers and their keys
		content.py           plain values and fingerprints
		source.py            details and differences of one object
		handlers/            type handlers
		described.py         handlers made in the Handlers tab
		handler_pages.py     that tab
		whole.py             complete copies
		transfer.py          what changes, checks, applying, undoing
		package.py, wire.py  packages of plain values
		jobs.py              transfers step by step, history, backups
		www/                 ZMI templates (DTML)
	tests/
```

Installs with pip and buildout. Only Python's standard library and Zope itself are used. Code style: tabs.

---

## 10. Limits to state in the README

- Both servers need the products whose objects are transferred.
- An object that refers directly to another object in the database can't be copied; its path is named.
- Very large trees take time to compare. Measured: 10,000 small templates in 1.7 seconds. A limit stops runaway comparisons.
  Fingerprints are not cached: an object can change through a part stored separately without getting a new revision itself, and a cache would then say "same" wrongly.
- Compare results are a moment's picture. The check in section 4, step 7, protects against edits made after it.

---

## 11. Tests

- Two or more fresh Zopes on one machine, with different base folders, users and contents. No real site is ever used.
- **Comparing:** every type equal after transfer; every meaningful change detected; meaningless ones ignored; same result across supported Python versions.
- **Transfers:** each row of 4.3, forced by a test server that drops, delays, repeats and corrupts requests. Also large files, blobs, ordered folders, non-English ids and texts.
- **Security:** hostile packages, wrong and old signatures, repeated requests, paths leaving the base, every permission missing in turn, sizes beyond the limits.
- **Release check:** the package contains no host names, addresses, paths or site names from the development environment.

What can't be tested here and needs outside testers: Windows and macOS, RelStorage, large ZEO installations.

---

## 12. Licence and credit

ZPL 2.1, as Zope itself. ZSyncer's authors are credited in the README. If any of its code is reused, its BSD
licence and copyright notice are included; the plan is to reuse none.

Before publishing: check the name for trademarks, and check again that it is free on PyPI.

---

## 13. Steps

| Step | Result |
|---|---|
| 1. Compare (built: 1.0.0a1) | Fingerprints, handlers, pairing, Compare page and diff. Changes nothing on any server, so useful and safe on its own |
| 2. Push and pull (built: 1.0.0a2) | Plans, parts, packages, backups, undo, history |
| 3. Finish (built: 1.0.0b1) | Approval by a second person, limits by type, database connections and mail hosts if allowed, developer methods (section 8), documentation, security review |
| 4. Release candidate (1.0.0rc1), then 1.0.0 | Published; users who install it report problems |

Each step ends with all tests passing.

---

## 14. Decisions (approved 2026-12-15)

| # | Question | Decision |
|---|---|---|
| 1 | Zope 5 as well? | Zope 6 only at first; add Zope 5 if its tests pass without special code |
| 2 | Default for folders | Update, keeping what exists only on the destination |
| 3 | Local roles | Keep the destination's; show differences |
| 4 | Database connections and mail hosts | Off by default, can be allowed in the settings of each server |
| 5 | Plain HTTP | Possible, per peer, with a permanent warning |
| 6 | Licence | ZPL 2.1 |
