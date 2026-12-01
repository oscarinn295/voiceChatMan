// manifiesto: genera ..\rsrc_windows_amd64.syso con un manifiesto "asInvoker" adentro.
//
// ¿Por qué? Windows tiene una heurística de "detección de instaladores": un .exe SIN manifiesto que
// se llama "instalar", "setup", "desinstalar"... pide permisos de administrador sí o sí ("La
// operación solicitada requiere elevación"). Con este manifiesto, los 4 ejecutables corren con los
// permisos normales del usuario. El linker de Go mete solo los .syso de la carpeta del paquete.
//
// Uso (lo corre compilar.ps1):  go run .\manifiesto
package main

import (
	"bytes"
	"encoding/binary"
	"os"
	"path/filepath"
)

const manifiesto = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity version="1.0.0.0" processorArchitecture="amd64" name="linkgestion.agente" type="win32"/>
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">
    <security><requestedPrivileges><requestedExecutionLevel level="asInvoker" uiAccess="false"/></requestedPrivileges></security>
  </trustInfo>
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1">
    <application><supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/></application>
  </compatibility>
</assembly>
`

func main() {
	le := binary.LittleEndian
	var sec bytes.Buffer
	w := func(v any) { binary.Write(&sec, le, v) }
	directorio := func(entrada, destino uint32) { // un directorio de recursos con una sola entrada (por id)
		w(uint32(0)) // características
		w(uint32(0)) // fecha
		w(uint32(0)) // versión mayor y menor (2 x uint16)
		w(uint16(0)) // entradas con nombre
		w(uint16(1))                 // entradas con id
		w(entrada)
		w(destino)
	}
	// Árbol: tipo 24 (RT_MANIFEST) -> id 1 -> idioma 0x0409 -> datos
	directorio(24, 0x80000000|24)
	directorio(1, 0x80000000|48)
	directorio(0x0409, 72)
	datos := []byte(manifiesto)
	w(uint32(88)) // RVA de los datos (el linker le suma la dirección de la sección: reubicación)
	w(uint32(len(datos)))
	w(uint32(0)) // página de códigos
	w(uint32(0))
	sec.Write(datos)
	for sec.Len()%8 != 0 {
		sec.WriteByte(0)
	}

	var f bytes.Buffer
	wf := func(v any) { binary.Write(&f, le, v) }
	inicioDatos := uint32(20 + 40)
	inicioReub := inicioDatos + uint32(sec.Len())
	inicioSimbolos := inicioReub + 10
	// Encabezado COFF
	wf(uint16(0x8664)) // AMD64
	wf(uint16(1))      // una sección
	wf(uint32(0))
	wf(inicioSimbolos)
	wf(uint32(1)) // un símbolo
	wf(uint16(0))
	wf(uint16(0))
	// Sección .rsrc
	f.Write([]byte(".rsrc\x00\x00\x00"))
	wf(uint32(0))
	wf(uint32(0))
	wf(uint32(sec.Len()))
	wf(inicioDatos)
	wf(inicioReub)
	wf(uint32(0))
	wf(uint16(1)) // una reubicación
	wf(uint16(0))
	wf(uint32(0x40000040)) // datos inicializados, lectura
	f.Write(sec.Bytes())
	// Reubicación: el campo de la entrada de datos (offset 72) es una RVA (IMAGE_REL_AMD64_ADDR32NB)
	wf(uint32(72))
	wf(uint32(0))
	wf(uint16(3))
	// Símbolo de la sección y tabla de strings vacía
	f.Write([]byte(".rsrc\x00\x00\x00"))
	wf(uint32(0))
	wf(int16(1))
	wf(uint16(0))
	wf(uint8(3)) // IMAGE_SYM_CLASS_STATIC
	wf(uint8(0))
	wf(uint32(4))

	exe, _ := os.Getwd()
	salida := filepath.Join(exe, "rsrc_windows_amd64.syso")
	if filepath.Base(exe) == "manifiesto" {
		salida = filepath.Join(filepath.Dir(exe), "rsrc_windows_amd64.syso")
	}
	if err := os.WriteFile(salida, f.Bytes(), 0o644); err != nil {
		panic(err)
	}
}
