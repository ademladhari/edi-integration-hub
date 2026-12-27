# OutboundNotAcknowledged

**Warning.** Comes when a partner has refused a message from us, or hasn't confirmed it within
`confirm_within_hours` from their `partner.yaml`. Our messages are the order responses.

## Impact on partners

They may not know whether we accepted their order, or that we changed or rejected it. They could be
waiting for goods that won't come.

## Check

1. Open [the order responses](http://localhost:8080/#/messages?type=ORDRSP) and look for this partner.
   The status says where it stopped:

   | Status | Meaning |
   | --- | --- |
   | Sent | It is in their outbox, and no CONTRL came back |
   | Rejected | Their CONTRL says no. The reason is on the message's page |
   | Created, Validated | It never got to the outbox: `make logs SERVICE=outbound` |

2. If it is *Sent*, did they fetch the file?

   ```
   docker compose --env-file .env -f ops/docker-compose.yml exec sftp ls -l /srv/sftp/partner-a/outbox
   ```

   | What you see | Meaning |
   | --- | --- |
   | The `ORDRSP_...` file, perhaps with many others | They don't collect anything |
   | It is gone | They have it, but their system doesn't confirm |

3. Did a confirmation arrive that we couldn't use? Look for
   [rejected ones](http://localhost:8080/#/messages?type=CONTRL&status=REJECTED). `UNKNOWN_REFERENCE` means
   that it names a file we never sent.

## Fix

- **They don't collect, or don't confirm:** call the partner's contact. Tell them the order number, and
  what the ERP answered. It is on the message's page.
- **They lost the file:** open the message and press *Send again*. It is the same file with the same
  reference, so they recognise it if they do have it.
- **They refused it:** correct our template `ordrsp.yaml`, then *Reprocess*. See
  [Reprocess after a fix](procedures/reprocess-after-a-fix.md). They get a new file with a new reference.
- **They never confirm, and that is agreed:** remove `confirm_within_hours`. It applies at once.

## Escalate

To the partner's contact by phone, if we changed or rejected the order. For a refusal that you don't
understand, to the developer on call.

## It is fixed when

The message shows *Confirmed*. The alert then ends by itself.
