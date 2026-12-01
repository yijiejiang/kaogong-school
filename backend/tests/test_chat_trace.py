from app.api.chat import _tool_detail, _tool_summary


def test_tool_detail_uses_known_keys():
    assert _tool_detail("web_search", {"query": "国考报名"}) == "国考报名"
    assert _tool_detail("read_web_page", {"url": "https://example.com"}) == (
        "https://example.com"
    )


def test_tool_detail_only_shows_title_for_save():
    detail = _tool_detail(
        "save_knowledge", {"title": "牛吃草模型", "content": "x" * 500}
    )
    assert detail == "牛吃草模型"


def test_tool_summary_counts_results():
    status, summary = _tool_summary(
        {"status": "success", "results": [{}, {}, {}]}
    )
    assert status == "done"
    assert "3" in summary


def test_tool_summary_marks_error():
    status, summary = _tool_summary({"status": "error", "message": "搜索失败"})
    assert status == "error"
    assert summary == "搜索失败"


def test_tool_summary_hides_empty_result():
    status, summary = _tool_summary({"status": "success"})
    assert status == "done"
    assert summary == ""
