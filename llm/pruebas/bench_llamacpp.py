r"""
bench_llamacpp.py - velocidad con llama.cpp (llama-bench), en CPU y en la GPU integrada

Usa EXACTAMENTE los mismos archivos de modelo (GGUF) que bajó Ollama, así la única diferencia entre
filas es el motor/dispositivo. llama-bench mide por separado:
  - lectura:     tokens/s procesando un prompt de 300 tokens (como el del asistente)
  - generación:  tokens/s escribiendo 60 tokens (como la respuesta en JSON)
Cada medición se repite 3 veces (llama-bench informa el promedio).

Variantes (carpetas de llm\llama.cpp):
  cpu         solo CPU, con 10 y 12 hilos
  vulkan      GPU integrada vía Vulkan (todas las capas en la GPU)
  sycl        GPU integrada vía SYCL (oneAPI)
  openvino    GPU integrada vía el backend OpenVINO de llama.cpp

Uso:  python llm\pruebas\bench_llamacpp.py cpu vulkan sycl openvino
Resultados: se agregan a llm\resultados\velocidad.jsonl.
"""
import json
import os
import subprocess
import sys
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
LLM = os.path.dirname(AQUI)
OLLAMA_M = os.path.join(LLM, "modelos", "ollama")
RESULTADOS = os.path.join(LLM, "resultados", "velocidad.jsonl")
MODELOS = [("qwen2.5", "3b"), ("qwen3.5", "4b"), ("gemma4", "e4b")]


def gguf(nombre, tag):
    """Ruta al GGUF del modelo dentro de la carpeta de Ollama (la capa 'model' del manifiesto)."""
    with open(os.path.join(OLLAMA_M, "manifests", "registry.ollama.ai", "library", nombre, tag), encoding="utf-8") as f:
        capas = json.load(f)["layers"]
    capa = next(c for c in capas if c["mediaType"].endswith("image.model"))
    return os.path.join(OLLAMA_M, "blobs", capa["digest"].replace(":", "-"))


def correr(variante, modelo_ruta, extra, env_extra=None):
    exe = os.path.join(LLM, "llama.cpp", variante, "llama-bench.exe")
    cmd = [exe, "-m", modelo_ruta, "-p", "300", "-n", "60", "-r", "3", "-o", "json"] + extra
    env = {**os.environ, **(env_extra or {})}
    t = time.perf_counter()
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=1800)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout)[-300:])
    datos = json.loads(p.stdout[p.stdout.index("["):])
    return datos, time.perf_counter() - t


if __name__ == "__main__":
    variantes = sys.argv[1:] or ["cpu", "vulkan", "sycl", "openvino"]
    os.makedirs(os.path.dirname(RESULTADOS), exist_ok=True)
    casos = []
    for v in variantes:
        if v == "cpu":
            casos += [("cpu", "CPU 10 hilos", ["-t", "10"], None), ("cpu", "CPU 12 hilos", ["-t", "12"], None)]
        elif v == "openvino":
            casos += [("openvino", "GPU (OpenVINO)", ["-ngl", "99"], {"GGML_OPENVINO_DEVICE": "GPU"})]
        else:
            casos += [(v, f"GPU ({v})", ["-ngl", "99"], None)]
    print(f"{'modelo':12} {'motor / dispositivo':22} {'lectura':>12} {'generación':>12} {'tiempo':>7}", flush=True)
    for nombre, tag in MODELOS:
        ruta = gguf(nombre, tag)
        for variante, etiqueta, extra, env in casos:
            try:
                datos, dur = correr(variante, ruta, extra, env)
                lect = next(d for d in datos if d.get("n_prompt", 0) > 0 and d.get("n_gen", 0) == 0)["avg_ts"]
                gen = next(d for d in datos if d.get("n_gen", 0) > 0 and d.get("n_prompt", 0) == 0)["avg_ts"]
                print(f"{nombre + ':' + tag:12} {etiqueta:22} {lect:8.1f} t/s {gen:8.1f} t/s {dur:6.0f}s", flush=True)
                with open(RESULTADOS, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"fecha": time.strftime("%Y-%m-%d %H:%M"), "motor": f"llama.cpp {variante}",
                                        "dispositivo": etiqueta, "modelo": f"{nombre}:{tag}",
                                        "lectura_tok_s": lect, "generacion_tok_s": gen}, ensure_ascii=False) + "\n")
            except Exception as e:
                print(f"{nombre + ':' + tag:12} {etiqueta:22} ERROR: {str(e)[:200]}", flush=True)
