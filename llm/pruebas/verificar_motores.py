r"""
verificar_motores.py - prueba de humo: cada motor carga cada modelo y genera 5 tokens.
Sirve para detectar errores de configuración en segundos, antes de una corrida larga.
Uso:  (venv de OpenVINO) python llm\pruebas\verificar_motores.py openvino
      (venv de Whisper, con Ollama corriendo) python llm\pruebas\verificar_motores.py ollama
"""
import json
import os
import sys
import time
import urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
LLM = os.path.dirname(AQUI)

if sys.argv[1] == "ollama":
    tags = json.loads(urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=10).read())
    print("modelos que ve Ollama:", [m["name"] for m in tags["models"]], flush=True)
    sys.path.insert(0, AQUI)
    import bench_ollama
    for m in ("qwen2.5:3b", "qwen3.5:4b", "gemma4:e4b"):
        t = time.perf_counter()
        try:
            cuerpo = {"model": m, "prompt": "Decí hola.", "stream": False, "think": False,
                      "options": {"num_predict": 5}}
            try:
                r = bench_ollama._enviar(cuerpo)
            except urllib.error.HTTPError as e:
                if e.code == 400:
                    cuerpo.pop("think"); r = bench_ollama._enviar(cuerpo)
                else:
                    raise
            print(f"OK  {m:12} {time.perf_counter() - t:5.1f}s  {r.get('response', '').strip()[:40]!r}", flush=True)
        except Exception as e:
            print(f"MAL {m:12} {type(e).__name__}: {str(e)[:150]}", flush=True)

elif sys.argv[1] == "openvino":
    import openvino_genai as g
    for carpeta in ("Qwen3.5-4B-int4-ov", "gemma-4-E4B-it-int4-ov"):
        ruta = os.path.join(LLM, "modelos", "openvino", carpeta)
        t = time.perf_counter()
        try:
            pipe = g.VLMPipeline(ruta, "CPU")
            cfg = g.GenerationConfig(); cfg.max_new_tokens = 5; cfg.do_sample = False
            cfg.apply_chat_template = False
            res = pipe.generate("Decí hola.", generation_config=cfg)
            print(f"OK  {carpeta:26} {time.perf_counter() - t:5.1f}s  {res.texts[0].strip()[:40]!r}  "
                  f"ttft={res.perf_metrics.get_ttft().mean:.0f}ms", flush=True)
            del pipe
        except Exception as e:
            print(f"MAL {carpeta:26} {type(e).__name__}: {str(e)[:200]}", flush=True)
