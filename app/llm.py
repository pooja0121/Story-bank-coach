"""Claude wrapper. With no API key (or MOCK_MODE=1) the app runs on deterministic scripted logic."""
import os
from dotenv import load_dotenv
load_dotenv()

def is_mock():
    return os.getenv("MOCK_MODE") == "1" or not os.getenv("ANTHROPIC_API_KEY")

def complete(system, user, max_tokens=400):
    import anthropic
    c = anthropic.Anthropic()
    r = c.messages.create(model=os.getenv("MODEL_NAME", "claude-sonnet-5-5"), max_tokens=max_tokens,
                          system=system, messages=[{"role": "user", "content": user}])
    return "".join(b.text for b in r.content if getattr(b, "text", None))
