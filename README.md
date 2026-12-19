# Products.ZInSync

Compares folders between Zope servers **by content**: what differs, on which side it changed, and the lines that differ. Then copies what you choose
from one to the other, with a preview before and an undo after.

Every transfer can be undone, but keep backups of your database, and try it on a test server first, as with any tool that changes data.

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
6. *Overview* shows the servers and the last transfers. *Compare* shows the differences. Select objects and choose the direction: a preview shows every change before anything happens.
7. *History*, on the server that was changed, can undo a transfer: press *Undo…* in its row.

A server that can't be reached from the other one (behind a firewall, for example) is added without an address. It can still start comparisons itself.

## What "same" means

Type, content, properties, permission settings, proxy roles and the order of ordered folders. Dates are shown, never used to
decide. Local roles are shown as a note, and can be removed on either side. Ownership, WebDAV locks and compiled code are ignored.

When two objects have once been seen equal, ZInSync can later say which side changed. It remembers this in its own object,
which is the only thing a comparison writes.

Supported: Folder, Folder (Ordered), BTreeFolder2, DTML Method, DTML Document, Script (Python), Page Template, File, Image, Z SQL Method,
External Method (the object, not its file on disk) and ZCatalog (indexes, columns and settings, not the entries). User folders, also those of Pluggable Auth, and Temporary Folders are never compared; database connections, mail hosts and other ZInSync objects only if both
administrators allow it.

## Objects of other products

ZInSync needs a **handler** for each type: it says which values are copied and which belong to one server. There are three ways, in this order:

1. The product brings its handler. Nothing is to do.
2. You make one in the *Handlers* tab, without programming: ZInSync reads the objects you have and lists their values, and you choose for each whether it is always
   copied, only with a new object, or never. A test copy must be equal before it is saved. The other server can get it with one button.
3. As a last resort an object is copied completely, as it is stored, with everything in it. The receiving server must allow that, and it is asked for each time.

What stays impossible: types whose product is not on both servers, data a product keeps outside Zope's database, and objects that are tied to others elsewhere in the database.

## Copying

- All or nothing: a transfer is one transaction. If anything fails, or someone edited the destination meanwhile, nothing is changed.
- Folders are updated; objects that exist only at the destination stay, unless you choose *Make it equal*.
- Owner and local roles stay those of the destination. A new object gets the local role *Owner* there only if the original has an *Owner*.
- Deletions, and overwriting edits made at the destination, need an extra confirmation.
- The receiving server can limit where and which types may be changed, and can hold every transfer until someone there approves it.
- Scripts and templates are copied with their proxy roles and permission settings, if the account used there may set them.

## Removing local roles

Zope gives the local role *Owner* to whoever adds an object, and it stays when the object moves to another server. In *Compare*, select objects and press *Remove local roles*, for this server or the other
one. Local roles are never copied between servers, because the same name can be another person there.

## Security

- Every request and answer is signed with the key from the pairing code. No Zope password is sent or stored.
- HTTPS is required, unless plain HTTP is allowed for a server. Signatures protect against changes, not against reading along.
- Objects travel as plain values, not as Python pickles, and scripts are compiled anew by the receiving server.
- Complete copies are the exception: they are pickles. They are off until you allow them for a server (to fetch one, on both servers), need a Manager on both sides, and are read with a short list of
  allowed classes. Still, allow them only for a server you trust completely.
- A server that may change objects can send scripts and templates, which are code. Allow that only for servers you trust.
- Fetching is the same the other way round: what you fetch arrives with your rights, code included. The preview names the objects, not their content: look at *Differences* first, and fetch only from servers you trust.
- A read-only server may still guess weak passwords in what it compares: fingerprints of equal content are equal. Let only servers you trust read.
- If a front-end server asks for a login, let requests to `…/<ZInSync id>/rpc` through: ZInSync checks them itself.
- An export (`.zexp`) of a ZInSync object contains its keys.
- Everyone with the permission "ZInSync: Compare" sees what the paired server allows this server to read.

## For authors of products

A package can bring the handlers for its own types: an entry point in the group `zinsync.types` names a subclass of `Products.ZInSync.handlers.TypeHandler`.
See [For developers](https://github.com/ssurfertuga/Products.ZInSync/blob/main/docs/developers.md).

## Reporting a problem

Open an issue at <https://github.com/ssurfertuga/Products.ZInSync/issues>.
Say what you did, what you expected and what happened, with the versions shown by *Test connection*, your front-end server if there is one, and the lines of the
Zope event log of both servers at that time. Check what you send: a log can contain names of your site.

**Never send** a pairing code or an export (`.zexp`) of a ZInSync object: both contain the key. Report security problems privately, with
*Report a vulnerability* at <https://github.com/ssurfertuga/Products.ZInSync/security>, not as an issue.

## Licence

Zope Public License (ZPL) 2.1. The idea goes back to ZSyncer; none of its code is used.
