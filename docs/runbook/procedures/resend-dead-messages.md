# Resend dead messages

**When:** the ERP was down or refused messages, and the reason is gone. **Takes:** two minutes.

1. Make sure that the ERP works again. Otherwise they come back as dead a minute later. In Grafana,
   [Overview](http://localhost:3001/d/hub-overview), *Tries to deliver per minute* shows *delivered* and hardly
   any *failed*. If nothing is being sent, resend a single message first.
2. Open [Undelivered](http://localhost:8080/#/undelivered) on the dashboard.
3. Under the dead messages, tick those to resend. The box at the top ticks all that are shown.
4. Press **Resend**. The line below says how many went out. Repeat it if there are more than the page shows.
5. Check: they leave the list. Open one: its history shows your user name and then *Delivered*.

**Can the ERP get an order twice?** No. Each message carries the same key at every try, and the ERP keeps one
document per key.

**To practise:** `make demo-traffic` leaves one dead message behind.
