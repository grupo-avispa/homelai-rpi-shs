from vosk import Model, KaldiRecognizer
model = Model("models/vosk/vosk-model-small-es-0.42")
w = "jardin"
print("ID in dictionary (-1 if not found): ", model.vosk_model_find_word(w))