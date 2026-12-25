# EDI integration hub

A small, working EDI hub. It receives UN/EDIFACT D.96A orders, despatch advices and invoices
from trading partners over SFTP, validates them, converts them to JSON for an ERP, sends
acknowledgements back, and recovers from failures.

**Status: in development.** The EDIFACT parser, the syntax validation and the business
rules for ORDERS, DESADV and INVOIC work. Acknowledgements and the services are not built yet. [PLAN.md](PLAN.md) has the
full plan and [docs/progress.md](docs/progress.md) shows what is done.

All partners, companies and products are synthetic.

## Develop

You need Git, [uv](https://docs.astral.sh/uv/) and GNU Make. uv fetches Python 3.12 if it is missing.
On Windows, install Make with `winget install ezwinports.make`, then open a new terminal.

```
make install      # dependencies and pre-commit hooks
make lint typecheck test
```

`make help` lists every target.

## Licence

[MIT](LICENSE)
