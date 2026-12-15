# Changes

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
