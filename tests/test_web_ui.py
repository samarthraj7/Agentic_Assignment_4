import re

from hub.web import APP_HTML


def test_dashboard_has_guided_demo_flow_and_readiness_state():
    expected = (
        "Train and compare models using your connected computers",
        "Connect computers",
        "Review the settings",
        "Watch the results",
        "No computers connected",
        "Create experiment plan",
        "Tune learning rate",
        "Maximize accuracy",
        "Safety check demo",
        "No experiments yet",
        "Fashion-MNIST training",
        "New experiment",
        "Past experiments remain available on the left",
        "Hidden layer:",
        "Verification ·",
        "Describe what Gemini should change",
        "Request changes",
        "plan-actions",
        "My computers",
        "Save limits",
        "Enable phone alerts",
        "Reports",
    )
    assert all(text in APP_HTML for text in expected)


def test_dashboard_keeps_required_live_controls():
    required_ids = {
        "connection", "sweep-list", "plan-goal", "plan-job", "hub-token", "plan-view",
        "dashboard", "chart", "nodes", "jobs", "approvals", "readiness",
    }
    html_ids = set(re.findall(r'id=["\']([^"\']+)', APP_HTML))
    assert required_ids <= html_ids
    assert "new EventSource" in APP_HTML
    assert "sessionStorage.setItem('mesh-token'" in APP_HTML
    assert "serviceWorker.register('/service-worker.js')" in APP_HTML


def test_dashboard_is_responsive_and_accessible():
    assert "@media(max-width:900px)" in APP_HTML
    assert "@media(max-width:560px)" in APP_HTML
    assert 'aria-label="Experiment goal"' in APP_HTML
    assert 'aria-label="Built-in job"' in APP_HTML
    assert 'aria-label="Access key"' in APP_HTML


def test_dashboard_uses_aero_inspired_dark_theme_tokens():
    expected_css = (
        "--bg:#090909",
        "--accent:#06aed4",
        "--text:#efeeec",
        "--radius:4px",
        'Satoshi,"Avenir Next",Inter',
        "radial-gradient(circle at 45% 8%",
        "backdrop-filter:blur(16px)",
    )
    assert all(token in APP_HTML for token in expected_css)
    assert "prefers-color-scheme:dark" not in APP_HTML


def test_guided_start_welcome_connect_then_work_lanes():
    for text in ("Welcome to <b>ExperimentMesh</b>", "Connect your laptops", "How many laptops will work on this?",
                 "Waiting for", "to come online", "Continue to the experiment", "Setup guide", "Who is doing what"):
        assert text in APP_HTML
    assert "NODE_NAME=${l.name} .venv/bin/python -m node.daemon" in APP_HTML  # one command per laptop, its own name
    assert "localStorage" in APP_HTML and "try{localStorage" in APP_HTML  # remembered per viewer, never required


def test_missing_access_key_opens_a_dialog_and_retries():
    assert 'id="key-dialog"' in APP_HTML and "This hub needs its access key" in APP_HTML
    assert "r.status===401&&options?.write" in APP_HTML and "retried:true" in APP_HTML  # one retry, never a loop


def test_background_experiment_selection_does_not_leave_the_current_page():
    # Approvals (and every other tab) flipped back to Experiments when the page auto-selected the latest run.
    body = APP_HTML[APP_HTML.index("async function selectSweep"):APP_HTML.index("function connectStream")]
    assert "show(" not in body


def test_running_coding_view_shows_live_agent_activity_and_a_stop_button():
    for text in ("What the agents are doing", 'id="coding-activity"', 'id="coding-now"', "Stop experiment",
                 "/coding-runs/${encodeURIComponent(activePlan.thread_id)}/events?after=", "/stop`",
                 "cancelled:'Stopped'"):
        assert text in APP_HTML
    assert "a.expires_at*1000<Date.now()" in APP_HTML  # expired approvals are not shown as pending


def test_commands_page_lists_new_user_commands_but_never_the_hub_key():
    for text in ('data-view="help"', 'href="#help" data-nav="help">Commands', "cli.mesh pause", "cli.mesh resume",
                 "approval_token", "cli.mesh agent connect", "cli.mesh join", "cli.mesh doctor", "PASTE-THE-KEY-HERE",
                 "See all commands"):
        assert text in APP_HTML
    import re
    # The team access key is a 64-hex secret: the public page must never contain one.
    assert not re.search(r"\b[0-9a-f]{64}\b", APP_HTML)
