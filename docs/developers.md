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
| `plan_undo(entry)` | The same for undoing entry number `entry` of the history |
| `run(plan, delete=False, overwrite=False)` | Makes the changes: `{state, changes, entry}` |

- `server` is the name in the *Servers* tab. `direction`: `push` or `pull`. `mode`: `update`, `replace` or `self`.
- A plan is `{id, changes, skipped, deletes, overwrites, needs_approval}`. **Look at `skipped`:** those objects are not copied, and `run` doesn't complain about them.
- `run` raises an error unless the changes are made. It refuses a plan that deletes or overwrites unless `delete=True` or `overwrite=True` is given.
- `state` is `done`, or `waiting` when someone on the other server must approve.
- A push is made on the other server at once. If the script fails afterwards, the push stays.

`status` is one of `same`, `changed-here`, `changed-there`, `conflict`, `different`, `only-here`, `only-there`, `other-type`, `unknown`, `no-access`, `not-compared`.

## Types of your own product

Without a handler, objects of a type can be compared, but not copied. A handler describes one or more classes:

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
| `ignored` | Attributes that are derived from others, or belong to one server |
| `text` | Labels shown line by line |
| `folder` | True if it holds other objects |
| `connection` | True if it belongs to one server, like a database connection |
| `change_permission` | Permission needed to update such an object |
| `create(cls, id)` | A new, empty object |
| `rebuild(obj, extra, data)` | Makes the derived attributes after the others are set |
| `pack_extra(obj)` | Further plain values for `rebuild` |
| `data(obj)` | `(size, chunks of bytes)` of large content, which `rebuild` gets as a file |

- Attributes must be plain values: text, numbers, bytes, dates, lists, tuples, sets and dictionaries. Anything else stops the copy with a message.
- Never send compiled code or anything that is executed as it is. `rebuild` must make it with Zope's restrictions: what arrives is not trustworthy.
- Both servers need the handler.
- An attribute you don't mention is still compared, under its own name.
- If a handler can't be loaded, the error is in the event log and its types are compared without it.
