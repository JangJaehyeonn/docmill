import asyncio

from docmill.server import build_server


def test_every_registrar_is_applied_and_only_business_tools_exposed() -> None:
    from docmill import server as server_module

    allowed = {
        "ping",
        "excel_to_report_ppt",
        "doc_to_task_table",
        "apply_template",
        "verify_numbers",
        "save_recipe",
        "run_recipe",
        "suggest_actions",
        "guarded_edit",
        "review_map",
        "preflight",
        "refresh_links",
        "check_official_style",
        "mask_text",
        "unmask_text",
        "find_contradictions",
        "compare_versions",
        "insert_image",
        "register_reviewer",
        "rehearse_review",
        "extract_segments",
        "apply_translation",
        "make_translation_notes",
        "consolidate_workbooks",
        "compare_periods",
        "make_hwpx_report",
        "index_workspace",
        "search_docs",
        "memo_to_ppt",
        "memo_to_xlsx",
    }
    names = {tool.name for tool in asyncio.run(server_module.build_server().list_tools())}
    assert server_module.TOOL_REGISTRARS
    assert names <= allowed
    assert "check_official_style" in names
    assert {"memo_to_ppt", "memo_to_xlsx"} <= names


def test_server_exposes_ping_tool() -> None:
    server = build_server()
    tools = asyncio.run(server.list_tools())
    assert "ping" in {tool.name for tool in tools}
