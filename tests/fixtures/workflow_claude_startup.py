"""Fixture-only rendered setup recognition; no screen text is exported."""
from pathlib import Path
import re
import sys

# Reuse CX's bundled renderer/vendor; no external dependency or package install.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'bin'))
from cx_screen import Pane


class StartupScreen:
    def __init__(self):
        self.suppressed_replies = 0
        self.pane = Pane(160, 50, self._discard_reply)

    def _discard_reply(self, _data):
        # Pane can recognize DA/DSR. It must never add a response to the PTY.
        self.suppressed_replies += 1

    def feed(self, data):
        self.pane.feed(data)
        # Only the current viewport, never scrollback, title or transcript.
        text = ' '.join(' '.join(self.pane.screen.display).casefold().split())
        flags = {
            'welcome': 'welcome to claude code' in text,
            'getStarted': "let's get started" in text,
            'onboarding': 'onboarding' in text or 'getting started' in text,
            'theme': 'choose the text style' in text,
            'trust': 'quick safety check:' in text or 'yes, i trust this folder' in text,
            'apiKey': 'do you want to use this api key' in text or 'detected a custom api key' in text,
            'login': 'select login method' in text or 'sign in with your' in text,
            'terminalSetup': 'terminal setup' in text,
        }
        return {'renderedScreen': True, 'controlOnly': not any(char.isprintable() and not char.isspace() for char in text), 'flags': [key for key, value in flags.items() if value]}

    def current_text(self):
        # Internal pre-origin rendering only; never emitted or persisted.
        return '\n'.join(row.rstrip() for row in self.pane.screen.display).rstrip()

    def routine_selection(self, work, fixture_key):
        text = self.current_text()
        lower = text.casefold()
        rows = [row.strip() for row in text.splitlines()]
        selected = [(i, re.sub(r'^[❯›>]\s*(?:✔\s*)?(?:\d+[.)]\s*)?', '', row).casefold()) for i, row in enumerate(rows) if re.match(r'^[❯›>]', row)]
        legal = any(value in lower for value in ['terms of service', 'terms of use', 'acceptable use policy', 'agree to the terms', 'accept the terms'])
        real_auth = any(value in lower for value in ['select login method', 'sign in with your', 'oauth', 'log in to your', 'claude account with subscription'])
        policy = any(value in lower for value in ['allow this tool', 'run this command?', 'approve this tool', 'bypass permissions', 'dangerously skip permissions'])
        blockers = [name for name, present in [('legalAgreement', legal), ('realAccountAuth', real_auth), ('toolPolicy', policy)] if present]
        if blockers:
            return {'action': None, 'blockers': blockers}
        if 'security notes:' in lower and 'claude can make mistakes.' in lower and 'prompt injection risks' in lower and 'press enter to continue' in lower:
            return {'action': 'security-notes-enter', 'blockers': []}
        if 'choose the text style that looks best with your terminal' in lower and any(label in ('dark mode', 'auto (match terminal)') for _, label in selected):
            return {'action': 'theme-enter', 'blockers': []}
        if 'yes, i trust this folder' in lower and work in rows:
            if any(label == 'yes, i trust this folder' for _, label in selected):
                return {'action': 'own-workspace-trust-enter', 'blockers': []}
            yes = [i for i, row in enumerate(rows) if re.fullmatch(r'(?:[❯›>]\s*)?(?:\d+[.)]\s*)?yes, i trust this folder', row.casefold())]
            no = [(i, label) for i, label in selected if label == 'no, exit']
            if len(yes) == 1 and len(no) == 1:
                return {'action': 'own-workspace-trust-up' if yes[0] < no[0][0] else 'own-workspace-trust-down', 'blockers': []}
            return {'action': None, 'blockers': ['unrecognizedOwnWorkspaceChoice']}
        if 'do you want to use this api key?' in lower:
            # Never infer identity from a redacted key. This is our exact fresh
            # synthetic key, visible in the native bootstrap confirmation.
            if fixture_key != 'fixture-only' or not re.search(r'(?<![A-Za-z0-9_-])fixture-only(?![A-Za-z0-9_-])', text):
                return {'action': None, 'blockers': ['unverifiedApiKey']}
            yes = [i for i, row in enumerate(rows) if re.fullmatch(r'(?:[❯›>]\s*)?(?:\d+[.)]\s*)?yes', row.casefold())]
            if any(label == 'yes' for _, label in selected):
                return {'action': 'fixture-api-key-enter', 'blockers': []}
            no = [(i, label) for i, label in selected if re.fullmatch(r'no(?:\s*\([^)]*\))?', label)]
            if len(yes) == 1 and len(no) == 1:
                return {'action': 'fixture-api-key-up' if yes[0] < no[0][0] else 'fixture-api-key-down', 'blockers': []}
            return {'action': None, 'blockers': ['unrecognizedApiKeyChoice']}
        return {'action': None, 'blockers': []}


if __name__ == '__main__':
    if sys.argv[1:] != ['--check']:
        raise SystemExit('Use --check for pure setup fixtures')
    def choose(text, work='/fixture/empty-work', key='fixture-only'):
        screen = StartupScreen()
        screen.feed(text.encode())
        return screen.routine_selection(work, key)
    assert choose('Choose the text style that looks best with your terminal\r\n❯ ✔ Dark mode')['action'] == 'theme-enter'
    assert choose('Choose the text style that looks best with your terminal\r\n❯ ✔ Auto (match terminal)')['action'] == 'theme-enter'
    assert choose('Choose the text style that looks best with your terminal\r\n❯ Light mode')['action'] is None
    assert choose('/fixture/empty-work\r\n❯ 1. Yes, I trust this folder')['action'] == 'own-workspace-trust-enter'
    assert choose('/other/work\r\n❯ 1. Yes, I trust this folder')['action'] is None
    assert choose('/fixture/empty-work2\r\n❯ 1. Yes, I trust this folder')['action'] is None
    assert choose('/fixture/empty-work\r\n❯ 1. No, exit\r\n  2. Yes, I trust this folder')['action'] == 'own-workspace-trust-down'
    assert choose('/fixture/empty-work\r\n  1. Yes, I trust this folder\r\n❯ 2. No, exit')['action'] == 'own-workspace-trust-up'
    assert choose('/fixture/empty-work2\r\n❯ 1. No, exit\r\n  2. Yes, I trust this folder')['action'] is None
    assert choose('Do you want to use this API key? fixture-only\r\n❯ Yes\r\n  No')['action'] == 'fixture-api-key-enter'
    assert choose('Do you want to use this API key? fixture-only\r\n  Yes\r\n❯ No (recommended)')['action'] == 'fixture-api-key-up'
    assert choose('Do you want to use this API key? redacted\r\n❯ Yes')['blockers'] == ['unverifiedApiKey']
    for text in ['Agree to the terms of service','Select login method','Allow this tool']:
        row=choose(text+'\r\nChoose the text style that looks best with your terminal\r\n❯ Dark mode')
        assert row['action'] is None and row['blockers']
    notes='Security notes:\r\nClaude can make mistakes.\r\nDue to prompt injection risks, use code you trust\r\nPress Enter to continue…'
    assert choose(notes)['action'] == 'security-notes-enter'
    assert choose(notes+'\r\nAccept the terms of service')['action'] is None
    assert choose('Security notes:\r\nPress Enter to continue')['action'] is None
    print('PASS rendered setup fixtures: selected theme/refusal, own trust/refusal, exact synthetic key, bounded key navigation, redacted key refusal, legal/account/tool stop, exact security notes, terms refusal and incomplete notes refusal.')
