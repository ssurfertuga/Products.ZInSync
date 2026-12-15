# Products.ZInSync

Compares folders between Zope servers **by content**: what differs, on which side it changed, and the lines that differ. Then copies what you choose
from one to the other, with a preview before and an undo after.

This is a release candidate: try it on test servers first.

- [Installing](https://github.com/ssurfertuga/Products.ZInSync/blob/main/docs/installation.md), also behind nginx or Apache
- [Using it](https://github.com/ssurfertuga/Products.ZInSync/blob/main/docs/guide.md)
- [For developers](https://github.com/ssurfertuga/Products.ZInSync/blob/main/docs/developers.md): scripts, and types of other products

## Requirements

Zope 6 and Python 3.10 or later on each server. Tested with Zope 6.0 and 6.4 on Python 3.14. Copying also needs blob storage in `zope.conf` (Zope's usual setup has it).

## Use

1. Install the package on both servers and restart them.
2. In the ZMI, add a **ZInSync** object to the folder you want to compare, on each server.
3. On the first server, tab *Servers*: add the second one by name and address. A pairing code is shown once.
4. On the second server, tab *Servers*: add the first one and enter the code.
5. On each server, open the other one's page, tick what it may do here and name a Zope user. The other server then sees and changes what
   this user may, and nothing more.
6. *Compare* shows the differences. Select objects and choose the direction: a preview shows every change before anything happens.
7. *History*, on the server that was changed, can undo a transfer: press *Undo…* in its row.

A server that can't be reached from the other one (behind a firewall, for example) is added without an address. It can still start comparisons itself.

## What "same" means

Type, content, properties, permission settings, proxy roles and the order of ordered folders. Dates are shown, never used to
decide. Local roles are shown as a note. Ownership, WebDAV locks and compiled code are ignored.

When two objects have once been seen equal, ZInSync can later say which side changed. It remembers this in its own object,
which is the only thing a comparison writes.

Supported: Folder, Folder (Ordered), BTreeFolder2, DTML Method, DTML Document, Script (Python), Page Template, File, Image, Z SQL Method and
External Method (the object, not its file on disk). Other types are "same" when equal and "unknown" otherwise. User folders and
ZInSync objects are never compared; database connections and mail hosts only if both administrators allow it.

## Copying

- All or nothing: a transfer is one transaction. If anything fails, or someone edited the destination meanwhile, nothing is changed.
- Folders are updated; objects that exist only at the destination stay, unless you choose *Make it equal*.
- Owner and local roles stay those of the destination.
- Deletions, and overwriting edits made at the destination, need an extra confirmation.
- The receiving server can limit where and which types may be changed, and can hold every transfer until someone there approves it.
- Scripts and templates are copied with their proxy roles and permission settings, if the account used there may set them.

## Security

- Every request and answer is signed with the key from the pairing code. No Zope password is sent or stored.
- HTTPS is required, unless plain HTTP is allowed for a server. Signatures protect against changes, not against reading along.
- No Python pickles are exchanged: objects travel as plain values, and scripts are compiled anew by the receiving server.
- A server that may change objects can send scripts and templates, which are code. Allow that only for servers you trust.
- A read-only server may still guess weak passwords in what it compares: fingerprints of equal content are equal. Let only servers you trust read.
- If a front-end server asks for a login, let requests to `…/<ZInSync id>/rpc` through: ZInSync checks them itself.
- An export (`.zexp`) of a ZInSync object contains its keys.
- Everyone with the permission "ZInSync: Compare" sees what the paired server allows this server to read.

## Other products' types

A package can describe its own types: an entry point in the group `zinsync.types` names a subclass of `Products.ZInSync.handlers.TypeHandler`.

## Reporting a problem

Open an issue at <https://github.com/ssurfertuga/Products.ZInSync/issues>.
Say what you did, what you expected and what happened, with the versions shown by *Test connection*, your front-end server if there is one, and the lines of the
Zope event log of both servers at that time. Check what you send: a log can contain names of your site.

**Never send** a pairing code or an export (`.zexp`) of a ZInSync object: both contain the key. Report security problems privately, with
*Report a vulnerability* at <https://github.com/ssurfertuga/Products.ZInSync/security>, not as an issue.

## Licence

Zope Public License (ZPL) 2.1. The idea goes back to ZSyncer; none of its code is used.
