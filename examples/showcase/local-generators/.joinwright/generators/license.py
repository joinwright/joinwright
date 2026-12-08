"""Our own license generator, which replaces joinwright's built-in one in this project."""

from joinwright import Context, NoOptions, generator, ops


@generator("license")
def company_license(opts: NoOptions, ctx: Context) -> list[ops.CreateFile]:
    """Add Acme's proprietary LICENSE."""
    return [ops.CreateFile("LICENSE", "Copyright (c) Acme Corp. All rights reserved.\n")]
