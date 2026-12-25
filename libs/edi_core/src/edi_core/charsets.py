"""Which text encoding each UNB syntax identifier (data element 0001) stands for.

Source: GS1 EANCOM 2002 S4, Part 3, data element 0001, read on 2026-12-25:
https://gs1.org/sites/gs1/files/docs/eancom/ean02s4/part3/dc1.htm

UNOX (ISO 2022) is missing on purpose. It switches alphabets with escape sequences, whose
bytes can look like separators, so splitting before decoding would not be safe.
"""

from types import MappingProxyType

PYTHON_CODECS = MappingProxyType(
    {
        "UNOA": "ascii",  # ISO 646, upper case only (the case rule is not enforced here)
        "UNOB": "ascii",  # ISO 646
        "UNOC": "iso8859-1",
        "UNOD": "iso8859-2",
        "UNOE": "iso8859-5",
        "UNOF": "iso8859-7",
        "UNOG": "iso8859-3",
        "UNOH": "iso8859-4",
        "UNOI": "iso8859-6",
        "UNOJ": "iso8859-8",
        "UNOK": "iso8859-9",
        "UNOW": "utf-8",  # ISO 10646-1, UTF-8
        "UNOY": "utf-8",  # ISO 10646-1 octets, in practice UTF-8
    }
)
