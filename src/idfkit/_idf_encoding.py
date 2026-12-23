"""The codec IDF text is written in, and the one EnergyPlus reads and writes.

EnergyPlus and its utilities work on bytes and expect UTF-8. On every release from 8.9.0 to 26.2.0 a
name holding a latin-1 byte stops the run: from 9.2 the input processor refuses the object ("must be
UTF-8 encoded"), and before it the first output request that names the object is refused. The output
files hold the names in the bytes of the input. So every file idfkit hands an EnergyPlus program is
UTF-8, whatever the document was read from, and every file it reads from one goes through
`decode_engine_text`.

Saving is another matter: a document read from an IDF file remembers the codec it was read in, so
that saving it writes the bytes it was read from. A UTF-8 file that began with a byte-order mark is
remembered as ``utf-8-sig``. The mark belongs to that file's text, so only a lossless rewrite of the
text puts it back: regenerated text, and every file idfkit writes for an EnergyPlus program, is
written without it, as the Transition programs report a mark on the first line as a severe error.
"""

from __future__ import annotations

import codecs
from pathlib import Path

#: The codec of every IDF file handed to EnergyPlus, ExpandObjects and the Transition programs (see
#: `idfkit.writers.save_engine_idf`), and of what they print.
ENGINE_ENCODING = "utf-8"

#: The codec of a document whose source does not choose one: built in code, read from epJSON, or
#: read from an IDF file that is all ASCII.
DEFAULT_IDF_ENCODING = ENGINE_ENCODING


def is_utf8(name: str) -> bool:
    """Whether the codec *name* is UTF-8, with or without the byte-order mark."""
    return codecs.lookup(name).name in ("utf-8", "utf-8-sig")


def source_encoding(doc: object, *, bom: bool) -> str:
    """The codec *doc*'s IDF file was read in, or UTF-8 for a document not read from one.

    Args:
        doc: The document.
        bom: Whether a byte-order mark the source file had is kept. ``False`` writes its UTF-8
            without the mark.
    """
    # Read with a default: a document pickled before the slot existed has no value in it.
    encoding: str = getattr(doc, "_source_encoding", None) or DEFAULT_IDF_ENCODING
    if not bom and encoding == "utf-8-sig":
        return "utf-8"
    return encoding


def misread_bom(doc: object) -> str:
    """What a UTF-8 byte-order mark reads as in the codec *doc*'s IDF file was read in.

    A caller who names latin-1 or cp1252 for a file that begins with the mark gets it as three
    characters of text. They are the mark again in that codec, and an unknown object in any other.
    """
    return codecs.BOM_UTF8.decode(source_encoding(doc, bom=False), errors="ignore")


def source_newline(doc: object) -> str | None:
    """The line ending of *doc*'s IDF file, ``"\\r\\n"`` or ``"\\n"``, or ``None`` when not read from one."""
    # Read with a default, as the encoding is: a document pickled before the slot existed has none.
    newline: str | None = getattr(doc, "_source_newline", None)
    return newline


def read_engine_text(path: str | Path) -> str:
    """The text of the local file *path*, which an EnergyPlus program wrote."""
    return decode_engine_text(Path(path).read_bytes())


def decode_engine_text(data: bytes) -> str:
    """The text of a file an EnergyPlus program wrote, with ``\\n`` line endings.

    Args:
        data: The file's bytes: UTF-8, or latin-1 where the input that produced it was latin-1. Bytes
            that are not UTF-8 are read as latin-1 one by one, so that a name a program cut in the
            middle of a character garbles that character and nothing else. The header of a CSV file
            holds every name on one line.
    """
    return decode_engine_line(data).replace("\r\n", "\n")


def decode_engine_line(line: bytes) -> str:
    """One line of such a file, or part of one, decoded as `decode_engine_text` decodes the whole."""
    return line.decode("utf-8", errors=_LATIN_1_FALLBACK)


def _read_as_latin_1(error: UnicodeError) -> tuple[str, int]:
    """Read the bytes a decoder refused as latin-1, and go on after them."""
    if not isinstance(error, UnicodeDecodeError):
        raise error
    return error.object[error.start : error.end].decode("latin-1"), error.end


_LATIN_1_FALLBACK = "idfkit.latin-1"
codecs.register_error(_LATIN_1_FALLBACK, _read_as_latin_1)
