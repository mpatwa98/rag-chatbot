from openrouter import OpenRouter

from config.config import get_settings

with OpenRouter(api_key=get_settings().openrouter_api_key) as open_router:
    res = open_router.embeddings.generate(
        input="The quick brown fox jumps over the lazy dog",
        model="nvidia/nemotron-3.5-embed-8b:free",
    )

    print(res)
