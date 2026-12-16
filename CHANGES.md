# Changes

## 1.0.1 (2026-12)

First published final version (1.0.0 was never released). Corrections to it:

- Folders with an object that leaves a link, a hook or a list in its folder can be copied: Site Error Log, Virtual Host Monster, Browser Id Manager, cache managers. The object makes these again there.
- A handler for a type whose objects refer to themselves no longer takes along values marked *Never copy*.
- Complete copies of objects that refer to their own class or to themselves can be read.
- Handlers can be made for types with temporary default values, such as ZCatalog.
- Undoing a deletion also works for objects with attributes that a normal copy refuses.

## 1.0.0 (2026-12)

Both servers need this version: it doesn't work together with 1.0.0rc1. Settings, servers and history stay.

- New tab *Handlers*: lists the types found, and lets you make a handler for types whose product brings none, without programming. It is tried with your objects before it is saved,
  and can be sent to the other server, where someone accepts it.
- Complete copies, as a last resort for types without a handler. They need an own right, a Manager on both servers, and are checked again by the receiving server.
- Other ZInSync objects can be compared and copied if both administrators allow it, without servers, keys, rights and history.
- More kinds of values can be copied: BTrees, counters, sets of them, files stored as blobs, time spans, decimals, UUIDs, and the inner objects of a product.
- Handlers of products can name values that stay on each server (`own`) and values only a new copy starts with (`only_new`).
- Undoing a deletion brings back everything, also the values that are never copied.
- When the two servers have different handlers for a type, the comparison says so.
- New permission *ZInSync: Manage handlers*.
- The message about missing rights says where to allow them, and the *Servers* tab says that one pairing code is enough for both directions.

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
