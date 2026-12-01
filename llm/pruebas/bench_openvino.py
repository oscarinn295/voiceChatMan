r"""
bench_openvino.py - velocidad de un modelo con OpenVINO GenAI, en CPU o en la GPU integrada (Iris Xe)

Mismo prompt que bench_ollama.py (el que va a usar el asistente) y misma respuesta corta, para que
se puedan comparar. OpenVINO informa sus propias métricas:
  - carga:      cargar y compilar el modelo para el dispositivo (la primera vez en GPU tarda más)
  - 1er token:  tiempo hasta la primera palabra de la respuesta (incluye leer el prompt)
  - genera:     tokens por segundo al escribir
Corre 4 veces por caso: la 1ra calienta, se reporta la del medio de las otras 3.

Uso (con el venv de OpenVINO):
  llm\venv-openvino\Scripts\python.exe llm\pruebas\bench_openvino.py CPU GPU
Resultados: se agregan a llm\resultados\velocidad.jsonl.
"""
import json
import os
import sys
import time

import openvino_genai as ov_genai

AQUI = os.path.dirname(os.path.abspath(__file__))
LLM = os.path.dirname(AQUI)
RESULTADOS = os.path.join(LLM, "resultados", "velocidad.jsonl")
MODELOS = {
    "qwen3.5:4b (OpenVINO INT4)": os.path.join(LLM, "modelos", "openvino", "Qwen3.5-4B-int4-ov"),
    "gemma4:e4b (OpenVINO INT4)": os.path.join(LLM, "modelos", "openvino", "gemma-4-E4B-it-int4-ov"),
}
sys.path.insert(0, AQUI)
from bench_ollama import PROMPT   # mismo prompt que en Ollama y llama.cpp


if __name__ == "__main__":
    dispositivos = sys.argv[1:] or ["CPU", "GPU"]
    os.makedirs(os.path.dirname(RESULTADOS), exist_ok=True)
    print(f"{'modelo':28} {'disp.':5} {'carga':>7} {'1er token':>9} {'genera':>11}  respuesta", flush=True)
    for nombre, ruta in MODELOS.items():
        for disp in dispositivos:
            try:
                # Qwen3.5 y Gemma 4 son multimodales (también entienden imágenes: "ForConditionalGeneration"):
                # se cargan con VLMPipeline. Le pasamos solo texto. Un modelo de solo texto, con LLMPipeline.
                with open(os.path.join(ruta, "config.json"), encoding="utf-8") as f:
                    multimodal = any("ConditionalGeneration" in a for a in json.load(f).get("architectures", []))
                t = time.perf_counter()
                pipe = (ov_genai.VLMPipeline if multimodal else ov_genai.LLMPipeline)(ruta, disp)
                carga = time.perf_counter() - t
                cfg = ov_genai.GenerationConfig()
                cfg.max_new_tokens = 60
                cfg.do_sample = False
                # Sin plantilla de chat: la de Gemma 4 usa sintaxis que el motor de plantillas de
                # OpenVINO no entiende ("Expected closing parenthesis..."). Para medir velocidad
                # alcanza con el prompt tal cual; el texto de la respuesta puede salir menos prolijo.
                if hasattr(cfg, "apply_chat_template"):
                    cfg.apply_chat_template = False
                corridas = []
                for n in range(4):
                    res = pipe.generate(PROMPT, generation_config=cfg) if multimodal else pipe.generate([PROMPT], cfg)
                    pm = res.perf_metrics
                    if n == 0:
                        continue
                    corridas.append({"ttft_s": pm.get_ttft().mean / 1000,
                                     "generacion_tok_s": pm.get_throughput().mean,
                                     "salida_tokens": pm.get_num_generated_tokens(),
                                     "respuesta": res.texts[0].strip()})
                m = sorted(corridas, key=lambda r: r["ttft_s"])[1]
                print(f"{nombre:28} {disp:5} {carga:6.1f}s {m['ttft_s']:8.2f}s {m['generacion_tok_s']:7.1f} t/s  "
                      f"{m['respuesta'][:70]!r}", flush=True)
                with open(RESULTADOS, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"fecha": time.strftime("%Y-%m-%d %H:%M"), "motor": "openvino-genai",
                                        "dispositivo": disp, "modelo": nombre, "carga_s": carga, **m},
                                       ensure_ascii=False) + "\n")
                del pipe
            except Exception as e:
                print(f"{nombre:28} {disp:5} ERROR: {type(e).__name__}: {str(e)[:200]}", flush=True)
