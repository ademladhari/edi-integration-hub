# Mapping files

A mapping file says how one partner's messages of one type become our own JSON. It lives in
`mappings/partners/<partner>/`, next to that partner's tables:

| File | Purpose |
| --- | --- |
| `partner.yaml` | the partner's name |
| `rules.yaml` | exceptions to the business rules (optional) |
| `orders.yaml`, `desadv.yaml`, `invoic.yaml` | one mapping per message type |
| `products.csv`, `units.csv`, ... | the partner's codes and ours, for `lookup` |

The hub reads these files for every incoming file, so a correction works without a restart.

## Example

```yaml
fields:
  number: BGM 2
  issued: {select: "DTM[137] 1.2", as: date}
  currency: {select: "CUX[2] 1.2", default: EUR}
  buyer:
    group: NAD[BY]
    fields: {gln: NAD 2, name: NAD 4}
  lines:
    each: LIN
    fields:
      number: LIN 1
      sku: {select: "LIN[3.2=EN] 3.1", lookup: products.csv}
      quantity: {select: "QTY[21] 1.2", as: decimal}
      unit: {select: "QTY[21] 1.3", lookup: units.csv}
```

The names on the left are fields of the canonical documents. [docs/schemas](schemas) lists them all.

## Selectors

| Selector | Meaning |
| --- | --- |
| `BGM 2` | segment BGM, element 2 |
| `DTM[137] 1.2` | the DTM whose qualifier is 137, element 1, component 2 |
| `PIA[5,2.2=SA] 2.1` | the PIA with qualifier 5 and `SA` in element 2, component 2 |
| `NAD[SU]/RFF[VA] 1.2` | in the group that starts with NAD SU, the RFF with qualifier VA |

A selector sees the segments of its own group and the first segment of each group directly below. It
doesn't look deeper, so a header field can never pick up a value from an order line by accident.

## Options

| Option | Effect |
| --- | --- |
| `as: decimal` | a number, with either decimal mark |
| `as: date` | a date, read in the format that the DTM segment names |
| `lookup: file.csv` | replaces the partner's code (first column) with ours (second column) |
| `default: value` | used when the message has no value there |
| `group:` with `fields:` | an object, from the first matching segment group |
| `each:` with `fields:` | a list, with one entry per matching segment group |

## When something is wrong

The message gets the status FAILED, and the error says where to look:

```
partner-a ORDERS, field lines[2].sku: '9522000010038' is not in products.csv (selector: LIN[3.2=EN] 3.1)
```

Correct the file, then reprocess the message.

A mistake in `rules.yaml` also gives FAILED, but earlier: the file isn't checked at all, and the
partner gets no answer until the rules are corrected and the message is reprocessed.

# Order responses: from our JSON to EDIFACT

A partner with a file `ordrsp.yaml` gets an ORDRSP for every order that the ERP has answered. The file is
a template that looks like the result:

```yaml
segments:
  - BGM+231+{number}+{decision|function}
  - DTM+137:{issued|date}:102
  - FTX+ACD+++{reason|text|optional}
  - RFF+ON:{order_number}
  - each: lines
    segments:
      - LIN+{number}+{decision|action}+{sku|products.csv}:EN
      - QTY+113:{confirmed}:{unit|units.csv}
  - UNS+S
  - CNT+2:{lines|count}
tables:
  function: {accepted: 29, changed: 30, rejected: 27}
  action: {accepted: 5, changed: 3, rejected: 7}
```

The names in braces are fields of [order_response](schemas/order_response.schema.json). `each:` repeats its
segments for every entry of a list, and the names inside belong to that entry. The hub adds UNB, UNH, UNT
and UNZ, and puts a `?` before special characters in the values. In the template itself, write `?+` for a
plus sign that is text.

| After the name | Effect |
| --- | --- |
| `date` | a date, written as CCYYMMDD |
| `count` | how many entries the list has |
| `text` | a long text, split into up to five parts of 70 characters |
| `optional` | without a value, the whole segment is left out. Otherwise a missing value is an error |
| `name` | replaces our word with the partner's code, from a table under `tables:` |
| `file.csv` | the same table that `lookup` uses for their messages, read from right to left |

The result is checked with the same rules that partners have to follow. If it isn't valid, the message is
FAILED and nothing is sent. Correct the template, then reprocess.
