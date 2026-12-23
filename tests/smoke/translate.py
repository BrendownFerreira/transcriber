"""Download the small translation model and translate a sentence with it."""

from transcriber.services.translation import Translator

translator = Translator("cpu")
translator.load("opus-mt-en-pt")
[text] = translator.translate(["The house is blue."], "pt", lambda fraction: None)
assert "casa" in text.lower(), text
print(text)
