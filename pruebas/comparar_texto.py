"""Compara un texto ya transcripto con un guion (sin usar el modelo).
Uso: comparar_texto.py guion.txt "texto transcripto" """
import sys
sys.path.insert(0, r"C:\Users\cacho\Desktop\linkgestion")
from wer import diferencias, normalizar, wer

ref = " ".join(l.strip() for l in open(sys.argv[1], encoding="utf-8") if l.strip())
texto = sys.argv[2]
n = len(normalizar(ref))
e = wer(texto, ref)
faltan, sobran = diferencias(texto, ref)
print(f"WER: {e * 100:.1f}% ({round(e * n)} errores en {n} palabras)  faltan={faltan}  sobran={sobran}")
