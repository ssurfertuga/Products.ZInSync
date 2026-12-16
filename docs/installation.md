# Installing ZInSync

ZInSync is needed on both servers, in the same version.

## Requirements

- Zope 6, Python 3.10 or later.
- Blob storage, for copying and backups. `zope.conf` needs a `<blobstorage>` around the file storage, which the usual setups have:

```
<zodb_db main>
	<blobstorage>
		blob-dir $INSTANCE/var/blobstorage
		<filestorage>
			path $INSTANCE/var/filestorage/Data.fs
		</filestorage>
	</blobstorage>
	mount-point /
</zodb_db>
```

Without it ZInSync still compares.

## The package

With pip, in the environment Zope runs in:

```
pip install Products.ZInSync
```

With buildout, add `Products.ZInSync` to the `eggs` of the Zope instance and pin its version.

Restart Zope. *ZInSync* is then in the Add list of every folder.

## Behind a front-end server

The address of the other server is the public URL of its ZInSync object, for example `https://www.example.org/news/zinsync`.
ZInSync sends POST requests to that address plus `/rpc`. The front-end server must let them through:

- **Login:** if it asks for a password, make an exception for `/rpc`. ZInSync checks the signature of each request itself.
- **Size:** a request is at most a third larger than the part size in Settings (512 KB by default, so about 700 KB).
- **Time:** making the changes of a large transfer can take longer than the usual 60 seconds. If the front-end server gives up earlier, nothing breaks: ZInSync
  says that the connection was lost and can ask for the result.
- **Headers:** those starting with `X-ZInSync-` must arrive, and come back, unchanged.
- **Copies:** a request must not be sent twice. A second copy is refused.

nginx:

```nginx
location = /news/zinsync/rpc {
	auth_basic off;
	client_max_body_size 8m;
	proxy_read_timeout 200s;
	proxy_pass http://zope/VirtualHostBase/https/www.example.org:443/VirtualHostRoot/news/zinsync/rpc;
}
```

Apache:

```apache
<Location "/news/zinsync/rpc">
	Require all granted
	LimitRequestBody 8388608
	ProxyPass "http://127.0.0.1:8080/VirtualHostBase/https/www.example.org:443/VirtualHostRoot/news/zinsync/rpc" timeout=200
</Location>
```

## Upgrading

Install the new version on both servers and restart them. Settings, servers and history stay. Two versions that can't work together say so.

1.0.0 and 1.0.0rc1 can't work together. After going back to 1.0.0rc1, handlers made in the *Handlers* tab are not used, and backups of complete copies can't be undone.

## Removing

Delete the ZInSync objects first, then remove the package and restart. The other way round leaves broken objects in the database.
