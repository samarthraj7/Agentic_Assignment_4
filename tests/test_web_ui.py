import re

from hub.web import APP_HTML


def test_dashboard_has_guided_demo_flow_and_readiness_state():
    expected = (
        "From a question to a verified model",
        "Connect nodes",
        "Review the plan",
        "Watch and verify",
        "No compute nodes online",
        "Generate guarded plan",
        "Tune learning rate",
        "Maximize accuracy",
        "Verification demo",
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


def test_dashboard_is_responsive_and_accessible():
    assert "@media(max-width:900px)" in APP_HTML
    assert "@media(max-width:560px)" in APP_HTML
    assert "aria-label','Experiment goal'" in APP_HTML
    assert "aria-label','Built-in job'" in APP_HTML
    assert "aria-label','Hub access token'" in APP_HTML
