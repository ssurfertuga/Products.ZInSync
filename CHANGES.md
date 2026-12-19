# Changes

## 1.1.0 (2026-12)

Install it on both servers. Settings, servers, handlers and history stay.

### New features

- Catalogs (ZCatalog, with all index types of Zope and the lexicon of text indexes) are compared and copied with their indexes, columns and settings. The entries stay on each server; the preview
  says how to fill the catalog afterwards.
- *Remove local roles* in the *Compare* tab: lists the local roles of the selected objects and everything in them, on this server or the other one, and removes those you tick. With preview, approval
  and undo, and as `plan_roles` in scripts.
- New first tab *Overview*: paired servers with the last comparison, transfers waiting for a decision, and the last transfers. The address of the object leads there. Visitors still see nothing.
- Values that can't be copied are named when a handler is made, in the comparison and in the preview, so that *Same* never hides a missing part.

### Bugs corrected

- Catalogs arrived without their indexes and columns, although the comparison said *Same*, and the lexicon of a text index was refused.
- New objects no longer get the local role *Owner* on the other server if the original has none.
- *Differences* showed the same text on both sides when a value was only stored as another type, such as the text 0 and the number 0. It now says so.
- A complete copy of a Temporary Folder became an ordinary folder. Temporary Folders are now left out, with the reason.
- After a change of the base folder, old entries of the history could be undone on other objects with the same path, and the places where other servers may make changes moved along. Such entries can't
  be undone any more, and the places stay the same folders.
- A removed server left its waiting transfers and handlers behind, for the next server with the same name.
- If the base folder no longer existed, it looked like a folder without objects, and *Make it equal* would have proposed to delete everything. It is an error now.
- A list with users without any local role, or with more than 1000 users, stopped *Remove local roles*.
- A Zope without Products.PythonScripts couldn't start with ZInSync installed.
- An answer that isn't HTTP, or is cut off, gave an error page instead of a message.
- If something unexpected failed right after a transfer was made, its changes could stay without an entry in the history. Everything is undone now.

Security, found in a review of the whole code. None can be used by visitors or strangers: they need a hostile paired server, or an account with rights in the ZMI:

- The page for approving could show something else than what was used: a package could contain an object twice, and cover up a deletion. Damaged packages are refused before they wait, and invisible
  characters that make code look different are shown. Changed types of properties are shown too.
- Undoing a transfer could give back a local role that was taken away since, also to the person who undoes. It now needs the permission *Change permissions*.
- A complete copy could run code of installed products and change classes for the whole Zope while it was read. Received copies are now read by a stricter reader, which doesn't call constructors and
  changes nothing but the copy. It is slower: about a second for every 5 MB.
- A complete copy could contain a hidden user folder. It is refused.
- A permission could be defined as a property, and then be changed by anyone who may change properties. Such properties are refused.
- Someone without the role Manager could choose an account for another server that has more rights in a folder further down. Without that role you can choose only your own account.
- Objects inside an object of another product could arrive with permission settings. They are refused.
- An update of an object could remove an attribute that protects it and exists only there. It is refused.
- One server could push the transfers and backups of other servers out of the history, or use up the room for waiting handlers. Each server has its own share now.
- An answer that never ends, a list without end, very many tiny parts, endless lists of changes, packages that are never fetched, and texts made to be compared slowly could keep the server busy. All have limits now. The limit of 50 unfinished transfers could be passed, and can't any more.

## 1.0.1 (2026-12)

First published final version (1.0.0 was never released).

### New features

None in this version.

### Bugs corrected

- Folders with an object that leaves a link, a hook or a list in its folder can be copied: Site Error Log, Virtual Host Monster, Browser Id Manager, cache managers. The object makes these again there.
- A handler for a type whose objects refer to themselves no longer takes along values marked *Never copy*.
- Complete copies of objects that refer to their own class or to themselves can be read.
- Handlers can be made for types with temporary default values, such as ZCatalog.
- Undoing a deletion also works for objects with attributes that a normal copy refuses.

## 1.0.0 (2026-12)

Both servers need this version: it doesn't work together with 1.0.0rc1. Settings, servers and history stay.

### New features

- New tab *Handlers*: lists the types found, and lets you make a handler for types whose product brings none, without programming. It is tried with your objects before it is saved,
  and can be sent to the other server, where someone accepts it.
- Complete copies, as a last resort for types without a handler. They need an own right, a Manager on both servers, and are checked again by the receiving server.
- Other ZInSync objects can be compared and copied if both administrators allow it, without servers, keys, rights and history.
- More kinds of values can be copied: BTrees, counters, sets of them, files stored as blobs, time spans, decimals, UUIDs, and the inner objects of a product.
- Handlers of products can name values that stay on each server (`own`) and values only a new copy starts with (`only_new`).
- When the two servers have different handlers for a type, the comparison says so.
- New permission *ZInSync: Manage handlers*.
- The message about missing rights says where to allow them, and the *Servers* tab says that one pairing code is enough for both directions.

### Bugs corrected

- Undoing a deletion brings back everything, also the values that are never copied.

## 1.0.0rc1 (2026-12)

- Release candidate.

## 1.0.0b1 (unreleased)

- Approval: transfers of a server can wait until someone on the receiving server approves them, with the differences shown.
- A server can be limited to certain types.
- Database connections and mail hosts can be compared and copied if both administrators allow it.
- `compare`, `plan`, `plan_undo` and `run` for Python Scripts and DTML.
- Documentation in `docs/`.
- Security: an object with proxy roles can be changed only by an account that has those roles.
- Security: attributes that would change the protection of an object's methods are refused.
- Security: the rights and the key of a server can be changed only by someone with the roles of the account it uses.
- Security: a repeated copy of a request is refused, and unfinished transfers of a server are limited in number and size.
- Undo leaves local roles alone that were changed after an update.

## 1.0.0a3 (unreleased)

- History: an *Undo…* button in each row that can be undone.

## 1.0.0a2 (unreleased)

- Push and pull with preview, confirmation, backup, history and undo.
- Rights per server: read, copy from here, change, delete, and where.
- Fixed: the content of an object inside a user folder could be asked for by its path.

## 1.0.0a1 (unreleased)

- First alpha: pairing, comparing by content, differences. Reads only.
