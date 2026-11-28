"""The live-link pipe must be local-only and reachable by the current user only."""
import test_edit_session  # noqa: F401  Initializes the tools import path.


def test_pipe_rejects_remote_clients_and_grants_only_the_current_user(monkeypatch):
    import win32api
    import win32con
    import win32pipe
    import win32security

    import agent_link

    created = {}
    real_create = win32pipe.CreateNamedPipe

    def spy(address, open_mode, pipe_mode, *rest):
        created["pipe_mode"] = pipe_mode
        created["security"] = rest[-1]
        return real_create(address, open_mode, pipe_mode, *rest)

    monkeypatch.setattr(win32pipe, "CreateNamedPipe", spy)
    with agent_link.AgentLink("FixtureSecurity"):
        pass

    assert created["pipe_mode"] & agent_link.PIPE_REJECT_REMOTE_CLIENTS
    security = created["security"]
    assert security is not None
    dacl = security.SECURITY_DESCRIPTOR.GetSecurityDescriptorDacl()
    assert dacl is not None
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        user, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
    finally:
        token.Close()
    aces = [dacl.GetAce(index) for index in range(dacl.GetAceCount())]
    assert [ace[2] for ace in aces] == [user]
    assert all(ace[0][0] == win32security.ACCESS_ALLOWED_ACE_TYPE for ace in aces)


def test_wrong_key_and_unknown_tool_fail_fast_instead_of_hanging():
    """A removed handshake or allowlist must fail here, not hang the suite."""
    from concurrent.futures import ThreadPoolExecutor
    from multiprocessing import AuthenticationError
    from queue import Queue

    import pytest

    from agent_link import AgentLink, LiveClient

    # The link closes first, so a call stuck on a mutated server gets EOF instead of hanging the pool.
    with ThreadPoolExecutor(max_workers=1) as pool, AgentLink("FixtureFast") as link:
        link.serve(Queue())
        wrong = pool.submit(LiveClient, dict(link.info, authkey="00" * 32), "FixtureFast")
        with pytest.raises(AuthenticationError):
            wrong.result(timeout=5)
        client = LiveClient(link.info, "FixtureFast")
        try:
            reply = pool.submit(client.call, "handle", {}).result(timeout=5)
            assert reply == {"ok": False, "error": "Unknown agent tool"}
        finally:
            client.close()
