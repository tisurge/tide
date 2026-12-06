"""Portable follow-up text. Agent selection belongs to Skill invocation, not Web."""


def handoff_pack(prompt, path, settings=None):
    # Keep the legacy URL field empty for older clients; never route to an agent.
    return {'prompt': prompt, 'path': str(path), 'url': '', 'mode': 'copy'}
