from dataclasses import dataclass, field
from enum import Enum

from joinwright import Context, Plan, generator, ops


class Kind(Enum):
    MIT = "mit"
    APACHE = "apache-2.0"


@dataclass
class LicenseOptions:
    kind: Kind = field(default=Kind.MIT, metadata={"help": "License to add."})
    holder: str | None = field(default=None, metadata={"help": "Copyright holder; mit only."})
    year: int | None = field(default=None, metadata={"help": "Copyright year; mit only."})

    def __post_init__(self) -> None:
        # MIT puts the copyright line in LICENSE; Apache-2.0's LICENSE is the verbatim text,
        # and its notice goes in per-file headers. A ValueError here is a usage error (exit 2).
        has_notice = self.holder is not None and self.year is not None
        if self.kind is Kind.MIT and not has_notice:
            raise ValueError("--holder and --year are required for --kind mit")
        if self.kind is Kind.APACHE and (self.holder is not None or self.year is not None):
            raise ValueError("--holder and --year don't apply to --kind apache-2.0")


@generator("license", options=LicenseOptions, description="Add a LICENSE file.")
def license_file(opts: LicenseOptions, ctx: Context) -> Plan:
    context = {"holder": opts.holder, "year": opts.year} if opts.kind is Kind.MIT else {}
    return Plan([ops.Render(f"{opts.kind.value}.txt.j2", "LICENSE", **context)])
