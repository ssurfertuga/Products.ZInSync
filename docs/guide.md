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
| Delete | Delete objects, or replace them by another type |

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
| Unknown | Not equal, and ZInSync has no handler for this type |
| Not compared | Belongs to one server: users, ZInSync objects, connections |

Type, content, properties, permission settings, proxy roles and the order in ordered folders count. Dates don't. Local roles are only mentioned.

## Copying

Tick objects and choose the direction. You see a preview first. For folders:

- **Copy the folder and everything in it:** adds and updates. What exists only at the destination stays.
- **Make it equal:** also deletes what exists only at the destination.
- **Only the folder itself:** its title, properties, permissions and order.

Tick an object that exists only at the destination to delete it there.

A transfer is made completely or not at all. Deletions, and overwriting edits made at the destination, need a confirmation.

## Undo

*History*, on the server that was changed, has an *Undo…* button in each row that can be undone. It shows a preview too, and can itself be undone.
Settings decide how many backups are kept.

## Database connections and mail hosts

They usually differ between servers and contain passwords, so they are left out. *Settings*, *Connections* allows them; both servers must do so. Connection strings and passwords are never
shown on a page, but a copy carries them.

## When something fails

| Message | What to do |
|---|---|
| The clocks of the two servers differ | Set the time automatically (NTP) on both |
| Something in front of the other server asks for a login | See *Behind a front-end server* in `installation.md` |
| The pairing code isn't known there | Make a new code on one server and enter it on the other |
| The connection was lost while the changes were made | *Ask again*: they were made completely or not at all |
| It was changed meanwhile | Someone edited the object: compare again |
| Both ZInSync objects have the same identity | One is a copy of the other: *New identity* in *Servers*, then pair again |

Errors on the other side are in its Zope event log.
