"""Schema <-> registry tutarlılığı - en kritik bütünlük testi."""


def test_schema_matches_registry():
    import aws_tools
    schema_names = {t["function"]["name"] for t in aws_tools.TOOL_SCHEMAS}
    registry_names = set(aws_tools.TOOL_REGISTRY.keys())
    assert schema_names == registry_names, (
        f"mismatch: only in schema {schema_names - registry_names}, "
        f"only in registry {registry_names - schema_names}"
    )


def test_destructive_tools_exist_in_registry():
    import aws_tools
    for name in aws_tools.DESTRUCTIVE_TOOLS:
        assert name in aws_tools.TOOL_REGISTRY, f"{name} destructive ama registry'de yok"
