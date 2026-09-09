from overlai.richtext import markdown_to_html


def test_bold_becomes_a_strong_element():
    assert "<strong>bold</strong>" in markdown_to_html("**bold**")


def test_italic_becomes_an_em_element():
    assert "<em>it</em>" in markdown_to_html("*it*")


def test_a_heading_becomes_a_real_heading():
    assert "<h1>Title</h1>" in markdown_to_html("# Title")


def test_a_bullet_list_becomes_a_list():
    html = markdown_to_html("- one\n- two")
    assert "<ul>" in html and "<li>one</li>" in html


def test_a_fenced_block_becomes_preformatted_code():
    html = markdown_to_html("```python\nx = 1\n```")
    assert "<pre>" in html and "x = 1" in html


def test_a_table_becomes_a_table():
    html = markdown_to_html("| a | b |\n| - | - |\n| 1 | 2 |")
    assert "<table>" in html and "<td>1</td>" in html


def test_html_in_the_markdown_is_escaped_rather_than_passed_through():
    assert "<script>" not in markdown_to_html("<script>alert(1)</script>")


def test_the_result_is_a_complete_document_so_receiving_apps_parse_it():
    html = markdown_to_html("hi")
    assert html.startswith("<!DOCTYPE html>")
    assert 'charset="utf-8"' in html
