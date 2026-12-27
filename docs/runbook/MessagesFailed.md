# MessagesFailed

**Critical.** Comes at once when a message is FAILED: **our own** file for this partner has a mistake or a
gap. The partner did nothing wrong.

## Impact on partners

The message doesn't reach the ERP. If `rules.yaml` is broken, the partner also gets no CONTRL, and every
further file from them fails.

## Check

Open [Undelivered](http://localhost:8080/#/undelivered), and then the message. The reason names the file:

| The error says | Look at |
| --- | --- |
| `'...' is not in products.csv` | A new article. Its number is missing in our table |
| `... rules.yaml: ...` | A mistake in that file, often made in the last change |
| `the message has no value for it` | **First look at the selector in the error.** If somebody changed it lately, it was that. Otherwise the partner writes this value in another place than before, or the file belongs to another partner |
| `... the document has no value for it` or `the result is not valid` | An order response, so a message from us: `ordrsp.yaml` |
| another field or selector | The mapping file of this message type, such as `orders.yaml` |

The files are in `mappings/partners/<partner>`. `git log -5 -- mappings` shows who changed what lately.

## Fix

[Correct the file, then reprocess](procedures/reprocess-after-a-fix.md). If the last change caused it, take
that change back. No restart is needed, and new messages are fine at once.

## Escalate

- Which article is meant, or what a value should mean: the partner's contact.
- The mapping can't express what the partner sends: the developer on call.

## It is fixed when

*Waiting for a corrected file* in [Grafana](http://localhost:3001/d/hub-overview) is 0, and the messages show
*Delivered*, or *Rejected* if the partner's file has errors of its own.
