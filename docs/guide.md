# Using ZInSync

## Pairing two servers

1. Add a *ZInSync* object to the folder to compare, on each server. It works in that folder and below it, never above.
2. First server, tab *Servers*: enter a name and the address of the other ZInSync object. Copy the pairing code; it is shown once.
3. Second server, tab *Servers*: enter a name, the address of the first one, and the code.
4. On each server, open the page of the other one and tick what it may do **here**. A new pairing allows nothing.
5. *Test connection* shows the versions and what this server may do there.

Only the server where you work must be able to reach the other one. For a server that can't be reached, leave the address empty.

### Rights

| Right | Allows the other server to |
|---|---|
| Read | Compare, and see content. Needed for all others |
| Copy | Fetch objects with everything in them, also passwords in properties |
| Change | Add and update objects |
| Delete | Delete objects, or replace them completely |
| Complete copies | Send and fetch objects exactly as they are stored, for types without a handler. See below |

They can be limited to paths and to types. Requests of the other server also use a Zope user you choose, and can do only what that user may.
A separate user for each server, with no more roles than needed, is the safest choice.

### Approval

With *Its changes wait in the Approval tab*, nothing the other server sends is done at once. Someone with the permission *ZInSync: Approve* sees what would change, with the
differences in scripts and templates, and approves or refuses. A transfer waits 14 days. If an object is edited meanwhile, the transfer fails and changes nothing.

ZInSync can't know who sits at the other server: it can't prevent the same person from sending and approving. Give *ZInSync: Approve* to other people than those who send.

## Comparing

| Status | Meaning |
|---|---|
| Changed here, Changed there | Only that side changed since both were last seen equal |
| Changed on both sides | Both changed |
| Different | Not equal, but never seen equal before, so the side isn't known |
| Only here, Only there | Exists on one side |
| Other type | Same id, another type of object |
| Unknown | Not equal, and there is no handler for this type, or the two servers have different ones |
| Not compared | Belongs to one server: users, ZInSync objects, connections |

Type, content, properties, permission settings, proxy roles and the order in ordered folders count. Dates don't. Local roles are only mentioned.

## Copying

Tick objects and choose the direction. You see a preview first. For folders:

- **Copy the folder and everything in it:** adds and updates. What exists only at the destination stays.
- **Make it equal:** also deletes what exists only at the destination.
- **Only the folder itself:** its title, properties, permissions and order.

Tick an object that exists only at the destination to delete it there.

A transfer is made completely or not at all. Deletions, and overwriting edits made at the destination, need a confirmation.

## Handlers: objects of other products

A handler tells ZInSync which values of an object are content and which belong to one server. Zope's usual types have one, and products can bring their own. The tab *Handlers*
lists every type found in the folder and says where its handler comes from.

### Make a handler

1. *Handlers*, *Make a handler* in the row of the type. ZInSync reads up to 20 of its objects and lists their values.
2. Choose for each value:

| Choice | Meant for |
|---|---|
| Always copy | Settings and content |
| Only when the object is new | What a new copy needs to start, but each server then changes itself |
| Never copy | Passwords, keys, caches, counters, logs |

3. *Try it* copies each object in memory, compares, and throws the copy away. Nothing is stored.
4. *Try and save* does the same and saves the handler, if every copy was equal.

ZInSync suggests *Never copy* for names such as `password`, `key` or `cache`, and doesn't show those values. **It can only go by the name:** look at each line. Never-copied values
are not compared either, so they can differ without being reported.

If a new copy would start without a value, the page says so. Some products make such a value themselves when they need it, others fail. If you aren't sure, choose *Only when the object
is new*.

*Line by line* shows a text with its changed lines in the differences, like a script.

### On the other server

Both servers need the same handler. *Send the handlers made here* sends them; they wait in the *Handlers* tab over there until someone looks at them and saves them. *Get the handlers made
there* works the other way. A handler is a description, never code.

If a newer version of the product stores a value the handler doesn't know, its objects become *Unknown* with the name of the value. Open the handler and save it again.

If the product later brings its own handler, that one is used, and the tab says so.

## Complete copies

The last resort, for objects that no handler can describe. The preview lists what can't be copied; where it is possible there is a box *Copy it completely*.

- The object arrives exactly as it is stored, with everything in it: also passwords, keys and logs.
- It replaces the object at the destination, with all it contains. Owner and local roles stay those of the destination. *Undo* brings the old one back.
- The receiving server must allow it, with *Complete copies* on its page for the sending server. To fetch one, both servers must. Whoever starts it and the account used on the other
  server must be Managers.
- Allow it only for a server you trust completely. ZInSync reads such a copy with a short list of allowed classes, but the object can still hold anything its product would run.
- Objects that refer to a folder they are in, or to an object beside them, and folders with users, connections or ZInSync objects in them, are refused.

## Undo

*History*, on the server that was changed, has an *Undo…* button in each row that can be undone. It shows a preview too, and can itself be undone.
Settings decide how many backups are kept.

## Database connections and mail hosts

They usually differ between servers and contain passwords, so they are left out. *Settings*, *Connections* allows them; both servers must do so. Connection strings and passwords are never
shown on a page, but a copy carries them.

## Other ZInSync objects

*Settings*, *ZInSync objects* lets them take part; both servers must do so. Only their title and limits are copied. Servers, keys, rights, handlers and history stay on each server, so a new
copy has none. The object you work with never takes part.

## When something fails

| Message | What to do |
|---|---|
| The clocks of the two servers differ | Set the time automatically (NTP) on both |
| Something in front of the other server asks for a login | See *Behind a front-end server* in `installation.md` |
| The pairing code isn't known there | Make a new code on one server and enter it on the other |
| The connection was lost while the changes were made | *Ask again*: they were made completely or not at all |
| It was changed meanwhile | Someone edited the object: compare again |
| The two servers have different handlers | Send yours in the *Handlers* tab, or install the same version of the product on both |
| Both ZInSync objects have the same identity | One is a copy of the other: *New identity* in *Servers*, then pair again |

Errors on the other side are in its Zope event log.
