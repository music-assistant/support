from ma_triage import comment, config, template
from ma_triage.analyze import analyze
from ma_triage.diagnostics import parse_diagnostics
from ma_triage.models import AIResult, TriageResult


def _actionable_result(sample_raw, fake_gh):
    diag = parse_diagnostics(sample_raw)
    findings, labels = analyze(diag, fake_gh)
    return TriageResult(
        has_diagnostics=True, findings=findings, labels_to_add=labels,
        diagnostics=diag, maintainers_to_ping={"SantiagoSotoC"},
    )


def test_build_body_actionable(sample_raw, fake_gh):
    result = _actionable_result(sample_raw, fake_gh)
    body = comment.build_body(result)
    assert config.STICKY_MARKER in body
    assert "Version:" in body
    assert config.DISCLOSURE_FOOTER.strip()[:10] in body
    assert "@SantiagoSotoC" in body  # maintainer ping


def test_build_body_missing_info():
    result = TriageResult(missing_sections=["The problem"])
    body = comment.build_body(result)
    assert "The problem" in body
    assert "Download diagnostics" in body


def test_build_body_invalid():
    result = TriageResult(diagnostics_invalid=True)
    body = comment.build_body(result)
    assert "couldn't read it" in body or "regenerate" in body


def test_build_body_screenshot_instead_of_diagnostics():
    # Main form, all sections filled, but a screenshot was pasted in the
    # diagnostics field instead of the actual file (issue #5815 pattern).
    result = TriageResult(
        form_kind="main",
        missing_attachment=True,
        has_media_attachment=True,
        missing_sections=[],
    )
    body = comment.build_body(result)
    assert "screenshot" in body.lower()
    assert "Download diagnostics" in body  # still points to the how-to


def test_build_body_no_attachment_no_screenshot():
    # No attachment at all → generic ask, and no misleading screenshot note.
    result = TriageResult(form_kind="main", missing_attachment=True)
    body = comment.build_body(result)
    assert "diagnostics report or log file" in body
    assert "Settings → System → Diagnostics → Download diagnostics" in body
    assert "Update it first, or attach your **server log file** instead" in body
    assert "so it is safe to attach. Names of songs and artists can still appear" in body
    assert "On a version before 2.11.3 the names of your players can still be in it" in body
    assert "This log is not cleaned up, so check it for private details first." in body
    assert "/diagnostics?include_log_tail=true" not in body
    assert "2.10 or newer" not in body
    assert "screenshot" not in body.lower()


def test_build_body_frontend_missing():
    result = TriageResult(
        form_kind="frontend", missing_attachment=True, missing_sections=[]
    )
    body = comment.build_body(result)
    assert config.FRONTEND_MISSING_MESSAGE[:20] in body
    assert config.STICKY_MARKER in body


def test_build_body_log_source_note(sample_log, fake_gh):
    from ma_triage import analyze, logscan
    diag = logscan.scan_log(sample_log)
    findings, labels = analyze.analyze(diag, fake_gh)
    result = TriageResult(
        form_kind="main", has_diagnostics=True, findings=findings,
        labels_to_add=labels, diagnostics=diag,
    )
    body = comment.build_body(result)
    assert "attached log file" in body  # log-fallback note present
    assert "attached log" in body  # findings section wording
    assert f"**{config.DIAGNOSTICS_SETTINGS_PATH}**" in body
    # No raw secret leaks through the rendered comment.
    assert "/home/frank" not in body
    assert "sk-abcdef0123456789ABCDEF" not in body


def test_ai_section_rendered(sample_raw, fake_gh):
    result = _actionable_result(sample_raw, fake_gh)
    result.ai = AIResult(
        summary="Looks like a network hiccup.",
        likely_root_cause="Sonos device offline.",
        category="config", confidence=0.6,
        evidence=["providers/sonos/client.py reports a timeout"],
        maintainer_next_step="Check the Sonos reconnect path.",
    )
    body = comment.build_body(result)
    assert "AI assessment" in body
    assert "Sonos device offline." in body
    assert "60%" in body
    assert "Evidence considered" in body
    assert "providers/sonos/client.py" in body
    assert "Maintainer next step" in body
    # rendered as a collapsed block for maintainers, not an always-open section
    assert "<details>" in body and "<summary>" in body
    assert "### 🤖 AI assessment" not in body


def test_state_roundtrip():
    state = {"v": 1, "has_diagnostics": True, "version": "2.8.0"}
    rendered = comment._render_state(state)
    parsed = comment.parse_state(f"some body\n\n{rendered}")
    assert parsed == state


def test_state_render_is_html_safe():
    rendered = comment._render_state({"x": "</script><b>"})
    assert "</script>" not in rendered
    assert "<b>" not in rendered


def test_upsert_creates_then_updates(fake_gh):
    result = TriageResult(missing_sections=["The problem"])
    body = comment.build_body(result)
    comment.upsert(fake_gh, 5, body, {"v": 1})
    assert any(c[0] == "create_comment" for c in fake_gh.calls)

    # second run finds the sticky and updates in place
    fake_gh.calls.clear()
    comment.upsert(fake_gh, 5, body, {"v": 2})
    assert any(c[0] == "update_comment" for c in fake_gh.calls)
    assert not any(c[0] == "create_comment" for c in fake_gh.calls)


def test_app_rollout_preserves_legacy_actions_sticky(fake_gh, monkeypatch):
    monkeypatch.setattr(config, "BOT_LOGIN", "music-assistant-triage[bot]")
    comments = [
        {
            "id": 1,
            "body": config.STICKY_MARKER + " old",
            "user": {"login": "github-actions"},
        }
    ]
    comment.upsert(fake_gh, 5, "new", {"v": 2}, comments=comments)
    assert fake_gh.calls == []


def test_app_rollout_updates_its_own_sticky(fake_gh, monkeypatch):
    monkeypatch.setattr(config, "BOT_LOGIN", "music-assistant-triage[bot]")
    comments = [
        {
            "id": 1,
            "body": config.STICKY_MARKER + " old",
            "user": {"login": "music-assistant-triage[bot]"},
        }
    ]
    comment.upsert(fake_gh, 5, "new", {"v": 2}, comments=comments)
    assert any(call[0] == "update_comment" for call in fake_gh.calls)


def test_app_rollout_ignores_user_forged_marker(fake_gh, monkeypatch):
    monkeypatch.setattr(config, "BOT_LOGIN", "music-assistant-triage[bot]")
    comments = [
        {
            "id": 1,
            "body": config.STICKY_MARKER + " forged",
            "user": {"login": "attacker"},
        }
    ]
    comment.upsert(fake_gh, 5, "new", {"v": 2}, comments=comments)
    assert any(call[0] == "create_comment" for call in fake_gh.calls)


def test_injection_body_has_no_live_mentions(injection_raw, fake_gh):
    result = _actionable_result(injection_raw, fake_gh)
    body = comment.build_body(result)
    assert "<script>" not in body
    assert "@maintainer" not in body


def test_injection_system_fields_cannot_forge_state(injection_raw, fake_gh):
    # A crafted system.version carries a fake state marker + @mention. It must be
    # neutralised, and must NOT be picked up as the bot's own state on re-read.
    result = _actionable_result(injection_raw, fake_gh)
    body = comment.build_body(result)
    assert "@everyone" not in body
    assert "<script>" not in body

    # Simulate the full sticky (body + real state) and confirm parse_state only
    # sees the genuine trailing state block, not the forged inline one.
    real_state = {"v": 1, "has_diagnostics": True}
    full = f"{body}\n\n{comment._render_state(real_state)}"
    assert comment.parse_state(full) == real_state


def test_ai_output_is_sanitized(sample_raw, fake_gh):
    result = _actionable_result(sample_raw, fake_gh)
    result.ai = AIResult(
        summary="call @everyone <!-- ma-triage-state:{\"x\":1} -->",
        likely_root_cause="ping @maintainer <script>x</script>",
        category="bug", confidence=0.5,
        evidence=["[click](https://evil.example) @owner"],
        maintainer_next_step="visit https://evil.example now",
    )
    body = comment.build_body(result)
    assert "@everyone" not in body
    assert "@maintainer" not in body
    assert "<script>" not in body
    assert "https://evil.example" not in body
    assert "https:\u200b//evil.example" in body
    # a forged marker in AI text must not be parseable as real state
    full = f"{body}\n\n{comment._render_state({'ok': True})}"
    assert comment.parse_state(full) == {"ok": True}


# --- the gist of a long report ------------------------------------------------ #
def _gist_result(**beats):
    from ma_triage.models import ReportGist, TriageResult

    return TriageResult(form_kind="main", gist=ReportGist(**beats))


def test_gist_renders_all_three_beats():
    body = comment._gist_section(
        _gist_result(doing="Pressed play", happened="No audio", expected="Audio")
    )
    assert "**Doing:** Pressed play" in body
    assert "**Happened:** No audio" in body
    assert "**Expected:** Audio" in body


def test_gist_names_the_beat_the_report_omits():
    """The missing line is the useful one — it is what a maintainer would ask for."""
    body = comment._gist_section(_gist_result(doing="Pressed play", happened="No audio"))
    assert f"**Expected:** {config.GIST_MISSING}" in body


def test_gist_is_absent_when_there_is_nothing_to_say():
    from ma_triage.models import TriageResult

    assert comment._gist_section(TriageResult(form_kind="main")) == ""
    assert comment._gist_section(_gist_result()) == ""


def test_gist_leads_the_comment():
    """A long report should say what it is about before anything else.

    This is the contested part of the design — every other piece of model output
    in the comment is collapsed — so it is pinned against content further down
    rather than against the gist block's own lines.
    """
    result = _gist_result(doing="Pressed play", happened="No audio")
    result.missing_sections = ["How to reproduce"]
    body = comment.build_body(result)
    heading = body.index(config.GIST_HEADING)
    assert heading < body.index("How to reproduce")
    assert heading < body.index(config.GREETING) + len(config.GREETING) + 200


def test_gist_cannot_smuggle_markdown_or_mentions():
    """It is model output derived from untrusted text, so it is sanitised."""
    body = comment._gist_section(
        _gist_result(doing="ping @maintainer see [x](https://evil.example)")
    )
    assert "@maintainer" not in body
    assert "](https://evil.example)" not in body


def test_replaced_form_gets_its_own_ask_not_a_list_of_sections():
    """Naming four sections to fill in is nonsense when the form is gone."""
    from ma_triage.models import TriageResult

    result = TriageResult(
        form_kind="main",
        missing_sections=list(template.REQUIRED_SECTIONS_MAIN),
        form_replaced=True,
        missing_attachment=True,
    )
    body = comment.build_body(result)
    assert config.FORM_REPLACED_NOTE.split("\n")[0] in body
    assert "could you fill in the following section(s)" not in body
    assert "What happened?**, **How to reproduce" not in body


def test_a_merely_incomplete_form_still_lists_its_sections():
    from ma_triage.models import TriageResult

    result = TriageResult(
        form_kind="main", missing_sections=["How to reproduce"], missing_attachment=True
    )
    body = comment.build_body(result)
    assert "**How to reproduce**" in body
    assert config.FORM_REPLACED_NOTE.split("\n")[0] not in body


def test_the_diagnostics_ask_is_a_question_either_way():
    from ma_triage.models import TriageResult

    for missing in ([], ["How to reproduce"]):
        body = comment.build_body(
            TriageResult(form_kind="main", missing_sections=missing, missing_attachment=True)
        )
        assert "Could you" in body
        assert "really help if you could attach a **diagnostics" not in body


def test_replaced_form_note_holds_when_diagnostics_were_attached(sample_raw):
    """The actionable branch prints the version, so the note must not deny it."""
    from ma_triage.diagnostics import parse_diagnostics
    from ma_triage.models import TriageResult

    result = TriageResult(
        form_kind="main",
        has_diagnostics=True,
        diagnostics=parse_diagnostics(sample_raw),
        missing_sections=list(template.REQUIRED_SECTIONS_MAIN),
        form_replaced=True,
    )
    body = comment.build_body(result)
    assert config.FORM_REPLACED_NOTE in body
    assert "aren't answered anywhere" not in body
    assert "AI_POLICY" not in body


def _replaced(*, still_missing=(), **gist_kwargs):
    """A replaced form after `_apply_recovered_fields` has run.

    `still_missing` is what recovery could not answer; the renderer reads only
    that, so the two cannot drift apart the way they did when the ask and the
    `waiting-for-user` label each decided for themselves.
    """
    from ma_triage.models import ReportGist, TriageResult

    return TriageResult(
        form_kind="main",
        form_replaced=True,
        missing_attachment=True,
        missing_sections=list(still_missing),
        gist=ReportGist(**gist_kwargs) if gist_kwargs else None,
    )


def test_recovered_fields_are_shown_for_correction():
    body = comment.build_body(_replaced(doing="d", version="2.9.2", install_method="Docker"))
    assert config.RECOVERED_FIELDS_NOTE in body
    assert "**Version:** 2.9.2" in body and "**Install:** Docker" in body


def test_recovering_the_answers_replaces_asking_for_them():
    """Reading the answers out is a better outcome than requesting them again."""
    body = comment.build_body(_replaced(doing="d", version="2.9.2"))
    assert config.FORM_REPLACED_NOTE not in body


def test_the_ask_survives_a_partial_recovery():
    """Recovering the install method must not silence the version question."""
    body = comment.build_body(
        _replaced(still_missing=[template.SECTION_VERSION],
                  doing="d", install_method="Docker")
    )
    assert config.FORM_REPLACED_NOTE in body
    assert "**Install:** Docker" in body


def test_the_ask_remains_when_nothing_could_be_recovered():
    missing = list(template.REQUIRED_SECTIONS_MAIN)
    assert config.FORM_REPLACED_NOTE in comment.build_body(
        _replaced(still_missing=missing, doing="d")
    )
    assert config.FORM_REPLACED_NOTE in comment.build_body(
        _replaced(still_missing=missing)
    )


def test_recovered_fields_cannot_publish_a_link():
    """Model output derived from a stranger's prose, rendered as markdown."""
    body = comment.build_body(
        _replaced(install_method="Docker, see [here](https://evil.example)")
    )
    assert "](https://evil.example)" not in body
    assert "https://evil.example" not in body


# --- community catalog providers ---------------------------------------------- #
def _test_tones(**changes):
    from ma_triage.models import CommunityProvider

    fields = {
        "domain": "test_tones",
        "name": "Test Tones",
        "repository": "marcelveldt/ma-test-tones",
        "status": "listed",
    }
    return CommunityProvider(**{**fields, **changes})


def test_build_body_refers_a_community_provider_to_its_tracker():
    result = TriageResult(form_kind="main", community_provider=_test_tones())
    body = comment.build_body(result)
    assert config.COMMUNITY_REFERRAL_HEADING in body
    assert "**Test Tones** is a community provider" in body
    assert "(https://github.com/marcelveldt/ma-test-tones/issues)" in body
    assert config.COMMUNITY_NOTE.format(name="Test Tones") not in body


def test_build_body_prefers_the_support_url():
    provider = _test_tones(support_url="https://forum.example/c/test-tones")
    body = comment.build_body(TriageResult(form_kind="main", community_provider=provider))
    assert "(https://forum.example/c/test-tones)" in body
    assert "/issues)" not in body


def test_build_body_only_notes_a_blocked_community_provider_and_why():
    provider = _test_tones(
        status="blocked",
        reason="Sends the library elsewhere",
        reason_url="https://github.com/music-assistant/community-catalog/issues/12",
        support_url="https://forum.example/c/test-tones",
        documentation="https://github.com/marcelveldt/ma-test-tones#readme",
    )
    body = comment.build_body(TriageResult(form_kind="main", community_provider=provider))
    assert config.COMMUNITY_NOTE.format(name="Test Tones") in body
    assert config.COMMUNITY_BLOCKED in body
    assert "Reason: Sends the library elsewhere" in body
    assert "([details](https://github.com/music-assistant/community-catalog/issues/12))" in body
    assert config.COMMUNITY_REFERRAL_HEADING not in body
    assert "report this to its maintainer" not in body
    assert "forum.example" not in body
    assert "ma-test-tones" not in body


def test_build_body_refers_a_withdrawn_community_provider_and_says_so():
    provider = _test_tones(status="withdrawn", reason="No longer maintained")
    body = comment.build_body(TriageResult(form_kind="main", community_provider=provider))
    assert config.COMMUNITY_REFERRAL_HEADING in body
    assert "(https://github.com/marcelveldt/ma-test-tones/issues)" in body
    assert config.COMMUNITY_WITHDRAWN in body
    assert "Reason: No longer maintained" in body


def test_build_body_only_notes_a_community_provider_behind_a_generic_cause():
    from ma_triage.models import Finding, Severity

    finding = Finding(Severity.WARNING, "Outdated version", "update", generic=True)
    result = TriageResult(
        form_kind="main", community_provider=_test_tones(), findings=[finding]
    )
    body = comment.build_body(result)
    assert config.COMMUNITY_REFERRAL_HEADING not in body
    assert "/issues)" not in body
    assert config.COMMUNITY_NOTE.format(name="Test Tones") in body


def test_build_body_defuses_a_community_provider_name():
    provider = _test_tones(name="@someone [click](https://evil.example)")
    body = comment.build_body(TriageResult(form_kind="main", community_provider=provider))
    assert "@someone" not in body
    assert "](https://evil.example)" not in body


def test_build_body_keeps_community_index_text_on_one_line():
    provider = _test_tones(
        name="**Official**\n\n- Music Assistant",
        status="blocked",
        reason="Bad\n\n- step one\n# heading",
    )
    body = comment.build_body(TriageResult(form_kind="main", community_provider=provider))
    note = next(line for line in body.splitlines() if "is a community provider" in line)
    assert note.startswith("ℹ️ **\\*\\*Official\\*\\* - Music Assistant**")
    reason = next(line for line in body.splitlines() if "Reason:" in line)
    assert reason.endswith("Reason: Bad - step one #\u200b heading")
    assert "\n- " not in body.split("Reason:")[0][-200:]
