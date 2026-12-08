from openrouter import OpenRouter

from config.config import get_settings

with OpenRouter(api_key=get_settings().openrouter_api_key) as open_router:
    res = open_router.chat.completions.create(
        model="nvidia/nemotron-3.5-embed-8b:free",
        messages=[
            {"role": "user", "content": "What is the capital of France?"}
        ]
    )

    print(res)
