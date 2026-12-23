"""The built-in ``license`` generator: add an MIT or Apache-2.0 LICENSE file.

It doubles as a small, complete example of a generator: an options dataclass (including an
``Enum`` and optional fields checked together in ``__post_init__``), and a ``Render`` op whose
templates are found in ``templates/`` next to this module.
"""

from dataclasses import dataclass, field
from enum import Enum

from joinwright import Context, Plan, generator, ops


class Kind(Enum):
    """The licenses the generator can add. The values are what ``--kind`` accepts."""

    MIT = "mit"
    APACHE = "apache-2.0"


@dataclass
class LicenseOptions:
    """Options of the ``license`` generator.

    ``holder`` and ``year`` are required for MIT, whose LICENSE contains the copyright line.
    They don't apply to Apache-2.0: its LICENSE is the verbatim license text, and the
    copyright notice goes in a short header in each source file instead.

    Raises:
        ValueError: if ``holder`` and ``year`` don't fit ``kind``, or ``holder`` is blank.
    """

    kind: Kind = field(default=Kind.MIT, metadata={"help": "License to add."})
    holder: str | None = field(default=None, metadata={"help": "Copyright holder; mit only."})
    year: int | None = field(default=None, metadata={"help": "Copyright year; mit only."})

    def __post_init__(self) -> None:
        # MIT puts the copyright line in LICENSE; Apache-2.0's LICENSE is the verbatim text,
        # and its notice goes in per-file headers. A ValueError here is a usage error (exit 2).
        has_notice = self.holder is not None and self.year is not None
        if self.kind is Kind.MIT and not has_notice:
            raise ValueError("--holder and --year are required for --kind mit")
        if self.kind is Kind.MIT and not str(self.holder).strip():
            raise ValueError("--holder must not be blank")
        if self.kind is Kind.APACHE and (self.holder is not None or self.year is not None):
            raise ValueError("--holder and --year don't apply to --kind apache-2.0")


@generator("license", options=LicenseOptions, description="Add a LICENSE file.")
def license_file(opts: LicenseOptions, ctx: Context) -> Plan:
    """Render ``mit.txt.j2`` or ``apache-2.0.txt.j2`` to ``LICENSE``.

    Only the MIT template uses ``holder`` and ``year``. Like any ``CreateFile``, this is a
    no-op if ``LICENSE`` already has the same content, and a conflict if it differs.
    """
    context = {"holder": opts.holder, "year": opts.year} if opts.kind is Kind.MIT else {}
    return Plan([ops.Render(f"{opts.kind.value}.txt.j2", "LICENSE", **context)])
