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
    )
    assert all(text in APP_HTML for text in expected)


def test_dashboard_uses_a_restrained_product_layout():
    assert "Experiment workspace" in APP_HTML
    assert "Create and run training experiments" in APP_HTML
    assert "classList.add('professional')" in APP_HTML
    assert "box-shadow:none!important" in APP_HTML
    assert "transform:none!important" in APP_HTML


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
    assert "aria-label','Access key'" in APP_HTML
