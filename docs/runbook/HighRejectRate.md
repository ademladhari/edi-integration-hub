# HighRejectRate

**Warning.** Comes when for 15 minutes more than 20% of a partner's messages were rejected, of at least five
in ten minutes.

## Impact on partners

Their rejected messages don't reach the ERP. They got a negative CONTRL for each, but often nobody there
reads those.

## Check

1. On the dashboard, open [Messages](http://localhost:8080/#/messages?status=REJECTED), and choose the partner.
2. Open three or four. Is it **always the same error**?
   - **Yes:** they changed something, such as a new program version, a new article or a new tax rate.
   - **No:** probably poor data. Look at who sends it.
3. When did it start? In Grafana, [Partners](http://localhost:3001/d/hub-partners), *Rejected share*.
4. Did **we** change something then? `git log --since=yesterday -- mappings specs libs`
5. All partners at once? Then it is us, not them.

## Fix

- **Their mistake:** tell the partner's contact. Send the document number, the marked value from the message
  page, and what the rule expects. They must send corrected files. A rejected message can't be reprocessed.
- **Our rule is too strict for this partner:** change it in their `rules.yaml` (see
  [mapping.md](../mapping.md)). It applies to the next file. They have to send the rejected ones again, with
  a new control reference.

## Escalate

To the developer on call, if we reject files that are right by the specification.

## It is fixed when

New messages of the partner are accepted. The alert ends about ten minutes later.
