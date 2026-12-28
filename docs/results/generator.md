# Generated messages against the validator

Written by `make generator-check`. Every file comes from [tools/generator](../../tools/generator),
which knows what is wrong with it. The hub's own code then has to find exactly that: one
error too many counts as a miss, just like none. All names, GLNs and GTINs are invented.

Run on 2026-12-26 with 10 partners, in 33 seconds on 24 processor threads (Windows, Python 3.12.13).

| What | Number |
| --- | ---: |
| Files | 16,104 (57 MB) |
| of these, second copies | 746 |
| Segments in the longest file | 24,996 |
| Good messages | 26,552 |
| accepted | 26,552 (**100%**) |
| Messages with an error | 11,301 |
| caught as the expected error, and no other | 11,301 (**100%**) |

## Good messages

| Type | Made | Accepted |
| --- | ---: | ---: |
| DESADV | 9,694 | 9,694 |
| INVOIC | 8,342 | 8,342 |
| ORDERS | 8,516 | 8,516 |

## Expected against caught errors

| Kind | Error | Expected code | Made | Caught |
| --- | --- | --- | ---: | ---: |
| wrong envelope count | segment count in UNT | `COUNT_MISMATCH` | 606 | 606 |
| wrong envelope count | message count in UNZ | `COUNT_MISMATCH` | 589 | 589 |
| missing segment | no BGM | `MISSING_SEGMENT` | 590 | 590 |
| missing segment | no date | `MISSING_SEGMENT` | 363 | 363 |
| missing segment | no UNS | `MISSING_SEGMENT` | 163 | 163 |
| bad code | unknown document type | `UNKNOWN_CODE` | 571 | 571 |
| bad code | unknown party role | `UNKNOWN_CODE` | 615 | 615 |
| bad code | unknown date format | `UNKNOWN_CODE` | 606 | 606 |
| bad check digit | GTIN | `INVALID_GTIN` | 218 | 218 |
| bad check digit | GTIN in PIA | `INVALID_GTIN` | 200 | 200 |
| bad check digit | GLN of a party | `INVALID_GLN` | 570 | 570 |
| totals that don't match | line amount | `WRONG_LINE_AMOUNT` | 93 | 93 |
| totals that don't match | line amount in an invoice | `WRONG_LINE_AMOUNT` | 174 | 174 |
| totals that don't match | total of the lines | `WRONG_LINE_TOTAL` | 123 | 123 |
| totals that don't match | total of the lines in an invoice | `WRONG_LINE_TOTAL` | 175 | 175 |
| totals that don't match | tax amount | `WRONG_TAX_AMOUNT` | 159 | 159 |
| totals that don't match | invoice total | `WRONG_INVOICE_TOTAL` | 180 | 180 |
| other | a date that doesn't exist | `INVALID_DATE` | 310 | 310 |
| other | letters in a quantity | `INVALID_TYPE` | 601 | 601 |
| other | document number too long | `TOO_LONG` | 624 | 624 |
| other | line number used twice | `DUPLICATE_LINE_NUMBER` | 524 | 524 |
| other | unknown segment | `UNKNOWN_SEGMENT` | 590 | 590 |
| other | segments in the wrong order | `WRONG_ORDER` | 613 | 613 |
| other | reference in UNT | `REFERENCE_MISMATCH` | 572 | 572 |
| other | reference in UNZ | `REFERENCE_MISMATCH` | 646 | 646 |
| other | file cut off | `UNTERMINATED_SEGMENT` | 645 | 645 |
| other | more despatched than ordered | `DESPATCHED_TOO_MUCH` | 181 | 181 |
