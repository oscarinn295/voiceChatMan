// lanzador: de este único programa salen los 5 ejecutables del agente (compilar.ps1 los arma):
//
//	borrar_datos.exe deja el agente "de fábrica" (sesiones y datos del usuario) sin desinstalarlo
//
//	instalar.exe     instala todo (instalar.ps1) y registra la tarea "linkgestion - agente" al iniciar sesión
//	calibrar.exe     calibración completa a mano (voz\calibrar.py)
//	agente.exe       levanta TODO y corre el asistente de voz; al cerrarlo, detiene lo que levantó
//	desinstalar.exe  detiene todo, borra las tareas programadas y pregunta antes de borrar datos
//
// Cuál es cuál lo decide la variable "modo" (go build -ldflags "-X main.modo=agente").
// Por debajo llama a PowerShell y a Python: acá solo se orquesta.
package main

import (
	"bufio"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

var modo = "agente"

var (
	raiz     string // carpeta agente\ (donde están los .exe)
	proyecto string // carpeta linkgestion\
	logs     string
	logFile  *os.File
)

func main() {
	exe, _ := os.Executable()
	raiz = filepath.Dir(exe)
	if filepath.Base(raiz) == "lanzador" { // corriendo con "go run" desde lanzador\
		raiz = filepath.Dir(raiz)
	}
	proyecto = filepath.Dir(raiz)
	logs = filepath.Join(raiz, "logs")
	os.MkdirAll(logs, 0o755)

	var codigo int
	switch modo {
	case "instalar":
		codigo = instalar()
	case "calibrar":
		codigo = calibrar()
	case "desinstalar":
		codigo = desinstalar()
	case "borrar_datos":
		codigo = borrarDatos()
	default:
		codigo = agente()
	}
	os.Exit(codigo)
}

// ---------- ayudantes ----------

func anotar(formato string, a ...any) {
	linea := fmt.Sprintf("[%s] %s", time.Now().Format("2006-01-02 15:04:05"), fmt.Sprintf(formato, a...))
	fmt.Println(linea)
	if logFile != nil {
		fmt.Fprintln(logFile, linea)
	}
}

func leerEnv() map[string]string {
	d := map[string]string{}
	f, err := os.Open(filepath.Join(raiz, ".env"))
	if err != nil {
		return d
	}
	defer f.Close()
	s := bufio.NewScanner(f)
	for s.Scan() {
		l := strings.TrimSpace(strings.TrimPrefix(s.Text(), "\uFEFF"))
		if l == "" || strings.HasPrefix(l, "#") || !strings.Contains(l, "=") {
			continue
		}
		k, v, _ := strings.Cut(l, "=")
		d[strings.TrimSpace(k)] = strings.Trim(strings.TrimSpace(v), `"'`)
	}
	return d
}

func valor(env map[string]string, k, defecto string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	if v := env[k]; v != "" {
		return v
	}
	return defecto
}

// powershell: corre un script con la consola de este programa (se ve lo que dice y se puede contestar)
func powershell(script string, args ...string) int {
	c := exec.Command("powershell.exe", append([]string{"-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script}, args...)...)
	c.Stdin, c.Stdout, c.Stderr = os.Stdin, os.Stdout, os.Stderr
	c.Dir = raiz
	if err := c.Run(); err != nil {
		if e, ok := err.(*exec.ExitError); ok {
			return e.ExitCode()
		}
		fmt.Println("no pude correr", script, ":", err)
		return 1
	}
	return 0
}

func pythonProyecto() string { return filepath.Join(proyecto, "venv", "Scripts", "python.exe") }
func pythonAgente() string   { return filepath.Join(raiz, "venv", "Scripts", "python.exe") }

func existe(p string) bool { _, err := os.Stat(p); return err == nil }

func pausaFinal() {
	fmt.Print("\nApretá Enter para cerrar esta ventana...")
	bufio.NewReader(os.Stdin).ReadString('\n')
}

// ---------- instalar.exe ----------

func instalar() int {
	sinTarea := flag.Bool("sin-tarea", false, "no registrar la tarea programada (para probar)")
	flag.Parse()
	fmt.Println("=== Instalación del agente de linkgestion ===")
	if c := powershell(filepath.Join(raiz, "instalar.ps1")); c != 0 {
		fmt.Println("\nLa instalación falló: mirá logs\\instalar_log.txt")
		pausaFinal()
		return c
	}
	if !existe(pythonProyecto()) {
		fmt.Println("\nOJO: no encuentro", pythonProyecto(), "(el Python del proyecto, con Whisper). Sin eso el asistente de voz no anda.")
	}
	if *sinTarea {
		fmt.Println("\n--sin-tarea: no registro la tarea programada.")
	} else if c := powershell(filepath.Join(raiz, "comun", "tarea.ps1"), "-Registrar", "-Exe", filepath.Join(raiz, "agente.exe")); c != 0 {
		fmt.Println("No pude registrar la tarea programada.")
		pausaFinal()
		return c
	}
	fmt.Println("\nListo. Siguientes pasos: calibrar.exe (una vez) y agente.exe.")
	pausaFinal()
	return 0
}

// ---------- calibrar.exe ----------

func calibrar() int {
	c := exec.Command(pythonProyecto(), filepath.Join(raiz, "voz", "calibrar.py"))
	c.Stdin, c.Stdout, c.Stderr = os.Stdin, os.Stdout, os.Stderr
	c.Dir = proyecto
	c.Env = append(os.Environ(), "PYTHONIOENCODING=utf-8")
	codigo := 0
	if err := c.Run(); err != nil {
		codigo = 1
		fmt.Println("la calibración terminó con error:", err)
	}
	pausaFinal()
	return codigo
}

// ---------- desinstalar.exe ----------

func desinstalar() int {
	simular := flag.Bool("simular", false, "solo mostrar lo que haría, sin tocar nada")
	flag.Parse()
	args := []string{}
	if *simular {
		args = append(args, "-Simular")
	}
	c := powershell(filepath.Join(raiz, "comun", "desinstalar.ps1"), args...)
	pausaFinal()
	return c
}

// ---------- borrar_datos.exe ----------

// borrarDatos: deja el agente "de fábrica" para otra cuenta u otra persona, sin desinstalarlo.
func borrarDatos() int {
	simular := flag.Bool("simular", false, "solo mostrar lo que borraría, sin tocar nada")
	respaldo := flag.Bool("respaldo", false, "antes de borrar, guardar una copia en datos\\respaldo_usuario_<fecha>")
	flag.Parse()
	args := []string{}
	if *simular {
		args = append(args, "-Simular")
	}
	if *respaldo {
		args = append(args, "-Respaldo")
	}
	c := powershell(filepath.Join(raiz, "comun", "borrar_datos.ps1"), args...)
	pausaFinal()
	return c
}

// saludo: "Hola <nombre de la cuenta vinculada>, ..." (datos\usuario.json lo escribe whatsapp.exe).
func saludo() string {
	var u struct {
		Nombre string `json:"nombre"`
	}
	if b, err := os.ReadFile(filepath.Join(raiz, "datos", "usuario.json")); err == nil {
		json.Unmarshal(b, &u)
	}
	if n := strings.TrimSpace(u.Nombre); n != "" {
		return "Hola " + n + ", en breve voy a estar disponible."
	}
	return "Hola, en breve voy a estar disponible."
}

// ---------- agente.exe ----------

// Job object de Windows: todo lo que lanzamos va adentro; si agente.exe se cierra (o se cuelga y lo
// matan), Windows cierra el job y mata a todos sus procesos (y a los hijos de ellos, como Chromium).
var (
	kernel32     = syscall.NewLazyDLL("kernel32.dll")
	pCreateJob   = kernel32.NewProc("CreateJobObjectW")
	pSetInfoJob  = kernel32.NewProc("SetInformationJobObject")
	pAssignJob   = kernel32.NewProc("AssignProcessToJobObject")
	pCreateMutex = kernel32.NewProc("CreateMutexW")
	job          uintptr
)

type limiteBasico struct {
	PerProcessUserTimeLimit int64
	PerJobUserTimeLimit     int64
	LimitFlags              uint32
	MinimumWorkingSetSize   uintptr
	MaximumWorkingSetSize   uintptr
	ActiveProcessLimit      uint32
	Affinity                uintptr
	PriorityClass           uint32
	SchedulingClass         uint32
}

type limiteExtendido struct {
	Basico                                                       limiteBasico
	IoInfo                                                       [6]uint64
	ProcessMemoryLimit, JobMemoryLimit, PeakProcess, PeakJobUsed uintptr
}

func crearJob() {
	h, _, _ := pCreateJob.Call(0, 0)
	if h == 0 {
		return
	}
	info := limiteExtendido{}
	info.Basico.LimitFlags = 0x2000 // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
	pSetInfoJob.Call(h, 9, uintptr(unsafe.Pointer(&info)), unsafe.Sizeof(info))
	job = h
}

func alJob(pid int) {
	if job == 0 {
		return
	}
	h, err := syscall.OpenProcess(0x0001|0x0100|0x0400, false, uint32(pid)) // TERMINATE | SET_QUOTA | QUERY
	if err != nil {
		return
	}
	pAssignJob.Call(job, uintptr(h))
	syscall.CloseHandle(h)
}

type proceso struct {
	nombre string
	cmd    *exec.Cmd
	log    *os.File
}

var (
	mu       sync.Mutex
	propios  []*proceso
	pgPropio bool
	pgBin    string
	pgDatos  string
)

const sinVentana = 0x08000000 // CREATE_NO_WINDOW

func archivoLog(nombre string) *os.File {
	ruta := filepath.Join(logs, nombre+".log")
	if existe(ruta) {
		os.Rename(ruta, filepath.Join(logs, nombre+".anterior.log"))
	}
	f, _ := os.Create(ruta)
	return f
}

// lanzar: arranca un servicio de fondo (sin consola), con su log, adentro del job.
func lanzar(nombre, programa string, args []string, dir string, env []string) error {
	f := archivoLog(nombre)
	c := exec.Command(programa, args...)
	c.Dir = dir
	c.Env = append(os.Environ(), env...)
	c.Stdout, c.Stderr = f, f
	c.SysProcAttr = &syscall.SysProcAttr{CreationFlags: sinVentana}
	if err := c.Start(); err != nil {
		f.Close()
		return err
	}
	alJob(c.Process.Pid)
	mu.Lock()
	propios = append(propios, &proceso{nombre, c, f})
	mu.Unlock()
	anotar("%-10s lanzado (PID %d), log en logs\\%s.log", nombre, c.Process.Pid, nombre)
	go func() {
		err := c.Wait()
		anotar("%-10s terminó (%v)", nombre, err)
	}()
	guardarPids()
	return nil
}

func guardarPids() {
	mu.Lock()
	defer mu.Unlock()
	servicios := map[string]int{}
	for _, p := range propios {
		servicios[p.nombre] = p.cmd.Process.Pid
	}
	exe, _ := os.Executable()
	d := map[string]any{"agente": map[string]any{"pid": os.Getpid(), "exe": exe, "inicio": time.Now().Format(time.RFC3339)},
		"servicios": servicios, "postgres_propio": pgPropio}
	b, _ := json.MarshalIndent(d, "", "  ")
	os.WriteFile(filepath.Join(logs, "pids.json"), b, 0o644)
}

func esperarHTTP(u string, hasta time.Duration) bool {
	fin := time.Now().Add(hasta)
	cliente := http.Client{Timeout: 3 * time.Second}
	for time.Now().Before(fin) {
		if r, err := cliente.Get(u); err == nil {
			r.Body.Close()
			if r.StatusCode < 500 {
				return true
			}
		}
		time.Sleep(700 * time.Millisecond)
	}
	return false
}

func puertoAbierto(puerto string) bool {
	c, err := net.DialTimeout("tcp", "127.0.0.1:"+puerto, 500*time.Millisecond)
	if err == nil {
		c.Close()
		return true
	}
	return false
}

func correrOculto(programa string, args ...string) (string, error) {
	c := exec.Command(programa, args...)
	c.SysProcAttr = &syscall.SysProcAttr{CreationFlags: sinVentana}
	out, err := c.CombinedOutput()
	return string(out), err
}

func postgresAndando(puerto string) bool {
	_, err := correrOculto(filepath.Join(pgBin, "pg_isready.exe"), "-h", "127.0.0.1", "-p", puerto, "-q")
	return err == nil
}

func levantarPostgres(puerto string) error {
	// Si ya está corriendo (aunque todavía no acepte conexiones), NO se arranca otro ni se lo detiene
	// al salir: no es nuestro. Se mira el puerto, pg_isready y pg_ctl status.
	_, errStatus := correrOculto(filepath.Join(pgBin, "pg_ctl.exe"), "status", "-D", pgDatos)
	if postgresAndando(puerto) || puertoAbierto(puerto) || errStatus == nil {
		anotar("postgres   ya estaba corriendo (no es mío: no lo voy a detener)")
		for i := 0; i < 60 && !postgresAndando(puerto); i++ {
			time.Sleep(time.Second)
		}
		return nil
	}
	anotar("postgres   arrancando en 127.0.0.1:%s...", puerto)
	// pg_ctl deja al servidor corriendo por su cuenta: NO va al job; al salir se detiene con pg_ctl stop
	c := exec.Command(filepath.Join(pgBin, "pg_ctl.exe"), "start", "-w", "-t", "60", "-D", pgDatos,
		"-l", filepath.Join(logs, "postgres.log"), "-o", "-p "+puerto+" -c listen_addresses=127.0.0.1")
	c.SysProcAttr = &syscall.SysProcAttr{CreationFlags: sinVentana}
	// OJO: sin capturar la salida. postgres hereda los "caños" de pg_ctl y, si los leyéramos,
	// esperaríamos para siempre (el servidor nunca los cierra). Lo que diga queda en logs\postgres.log.
	if err := c.Run(); err != nil {
		return fmt.Errorf("pg_ctl start: %v", err)
	}
	pgPropio = true
	guardarPids()
	anotar("postgres   listo")
	return nil
}

// usuarioEnv: una variable de entorno de USUARIO (HKCU\Environment), no la del sistema.
func usuarioEnv(nombre string) string {
	out, err := correrOculto("reg.exe", "query", `HKCU\Environment`, "/v", nombre)
	if err == nil {
		for _, l := range strings.Split(out, "\n") {
			campos := strings.Fields(l)
			if len(campos) >= 3 && strings.EqualFold(campos[0], nombre) {
				return os.ExpandEnv(strings.Join(campos[2:], " "))
			}
		}
	}
	return os.Getenv(nombre)
}

func buscarOllama() string {
	p := filepath.Join(os.Getenv("LOCALAPPDATA"), "Programs", "Ollama", "ollama.exe")
	if existe(p) {
		return p
	}
	if p, err := exec.LookPath("ollama.exe"); err == nil {
		return p
	}
	return ""
}

func levantarOllama(modelo string) {
	ollama := buscarOllama()
	if ollama == "" {
		anotar("ollama     NO encuentro ollama.exe: sin LLM, /pedido no va a andar")
		return
	}
	// La app de la bandeja levanta su propio servidor con una carpeta de modelos vieja: se cierra
	// (la app y cualquier ollama.exe que no sea nuestro; todavía no lanzamos ninguno).
	for _, imagen := range []string{"ollama app.exe", "ollama.exe"} {
		if out, err := correrOculto("taskkill.exe", "/F", "/IM", imagen); err == nil {
			anotar("ollama     cerré %q: %s", imagen, strings.TrimSpace(out))
		}
	}
	for i := 0; i < 20 && puertoAbierto("11434"); i++ {
		time.Sleep(300 * time.Millisecond)
	}
	modelos := usuarioEnv("OLLAMA_MODELS")
	anotar("ollama     OLLAMA_MODELS (usuario) = %s", modelos)
	env := []string{"OLLAMA_HOST=127.0.0.1:11434"}
	if modelos != "" {
		env = append(env, "OLLAMA_MODELS="+modelos)
	}
	if err := lanzar("ollama", ollama, []string{"serve"}, filepath.Dir(ollama), env); err != nil {
		anotar("ollama     no lo pude lanzar: %v", err)
		return
	}
	if esperarHTTP("http://127.0.0.1:11434/api/version", 60*time.Second) {
		anotar("ollama     listo; cargando %s en memoria...", modelo)
		cuerpo := fmt.Sprintf(`{"model":%q,"keep_alive":"30m"}`, modelo)
		cliente := http.Client{Timeout: 5 * time.Minute}
		if r, err := cliente.Post("http://127.0.0.1:11434/api/generate", "application/json", strings.NewReader(cuerpo)); err == nil {
			io.Copy(io.Discard, r.Body)
			r.Body.Close()
			anotar("ollama     modelo %s cargado (HTTP %d)", modelo, r.StatusCode)
		}
	}
}

func agente() int {
	texto := flag.String("texto", "", "saltear la grabación y mandar este pedido (prueba sin micrófono)")
	confirmar := flag.String("confirmar", "no", "con --texto: respuesta a '¿Confirmás?' (si o no)")
	respuestas := flag.String("respuestas", "", "con --texto: respuestas a las preguntas de una rutina, separadas por |")
	flag.Parse()

	logFile = archivoLog("agente")
	defer logFile.Close()

	// Uno solo por sesión
	nombreMutex, _ := syscall.UTF16PtrFromString(`Local\linkgestion-agente`)
	if h, _, err := pCreateMutex.Call(0, 0, uintptr(unsafe.Pointer(nombreMutex))); h == 0 || err == syscall.Errno(183) {
		anotar("agente.exe ya está corriendo: no lo arranco dos veces.")
		return 1
	}
	crearJob()

	env := leerEnv()
	if env["POSTGRES_PASSWORD"] == "" {
		anotar("falta agente\\.env (con POSTGRES_PASSWORD): corré instalar.exe primero")
		return 1
	}
	pgBin = filepath.Join(raiz, "motores", "pgsql", "bin")
	pgDatos = filepath.Join(raiz, "datos", "postgres")
	pgPuerto := valor(env, "PG_PUERTO", "5433")
	waPuerto := valor(env, "WHATSAPP_PUERTO", "8080")
	navPuerto := valor(env, "NAVEGADOR_PUERTO", "8090")
	apiPuerto := valor(env, "API_PUERTO", "8000")
	modelo := valor(env, "LLM_MODELO", "gemma4:e4b")
	clave := url.QueryEscape(env["POSTGRES_PASSWORD"])
	dbURL := fmt.Sprintf("postgresql://linkgestion:%s@127.0.0.1:%s/linkgestion", clave, pgPuerto)
	datos := filepath.Join(raiz, "datos")
	media := filepath.Join(raiz, "media")
	os.MkdirAll(media, 0o755)

	var limpiar sync.Once
	detenerTodo := func() {
		limpiar.Do(func() {
			anotar("deteniendo lo que levanté...")
			mu.Lock()
			for i := len(propios) - 1; i >= 0; i-- {
				p := propios[i]
				if p.cmd.ProcessState == nil {
					p.cmd.Process.Kill() // por PID propio (y el job se lleva a los hijos, como Chromium)
				}
			}
			mu.Unlock()
			if job != 0 {
				syscall.CloseHandle(syscall.Handle(job))
			}
			if pgPropio {
				out, err := correrOculto(filepath.Join(pgBin, "pg_ctl.exe"), "stop", "-D", pgDatos, "-m", "fast", "-w", "-t", "20")
				anotar("postgres   detenido (%v) %s", err, strings.TrimSpace(out))
			}
			os.Remove(filepath.Join(logs, "pids.json"))
			anotar("listo, todo detenido.")
		})
	}
	defer detenerTodo()
	señales := make(chan os.Signal, 1)
	signal.Notify(señales, os.Interrupt, syscall.SIGTERM) // Ctrl+C, cerrar la ventana, cerrar sesión
	go func() {
		<-señales
		detenerTodo()
		os.Exit(0)
	}()

	anotar("=== agente de linkgestion ===  (carpeta %s)", raiz)
	guardarPids()

	// 1) el saludo, mientras arranca todo
	hola := exec.Command("powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
		filepath.Join(raiz, "comun", "decir.ps1"), "-Texto", saludo())
	hola.SysProcAttr = &syscall.SysProcAttr{CreationFlags: sinVentana}
	// Sin el saludo "Hola, en breve voy a estar disponible" (pedido del usuario, 2026-11-30):
	// para volver a tenerlo, SALUDO=1 en el entorno.
	if os.Getenv("VOZ") != "0" && os.Getenv("SALUDO") == "1" && hola.Start() == nil {
		alJob(hola.Process.Pid)
		go hola.Wait()
	}

	comunes := []string{"PYTHONUNBUFFERED=1", "PYTHONIOENCODING=utf-8", "DATOS_DIR=" + datos, "MEDIA_DIR=" + media}

	// Vigilante de errores (siempre, pedido del usuario 2026-11-30): anota en logs\errores.log.
	if v := filepath.Join(raiz, "comun", "vigilante.ps1"); existe(v) {
		lanzar("vigilante", "powershell.exe", []string{"-NoProfile", "-ExecutionPolicy", "Bypass", "-File", v},
			raiz, nil)
	}

	// 2) todo en paralelo: ollama, navegador y auditor ya; whatsapp y la API apenas esté la base.
	// El auditor (agente\auditor\, lo hace otro) no se espera: si no anda, el agente sigue igual.
	auditorPuerto := valor(env, "AUDITOR_PUERTO", "8100")
	if os.Getenv("SIN_AUDITOR") == "1" {
		anotar("auditor    SIN_AUDITOR=1: no lo lanzo")
	} else if script := filepath.Join(raiz, "auditor", "servicio.py"); !existe(script) {
		anotar("auditor    no está %s: sigo sin auditor", script)
	} else if puertoAbierto(auditorPuerto) {
		anotar("auditor    el puerto %s ya está ocupado: no lo lanzo", auditorPuerto)
	} else {
		lanzar("auditor", pythonAgente(), []string{script}, filepath.Join(raiz, "auditor"),
			append(comunes, "AUDITOR_PUERTO="+auditorPuerto,
				"AUDITOR_PRUEBA_INICIAL="+valor(env, "AUDITOR_PRUEBA_INICIAL", "1")))
	}
	// Vigilante (piloto 2026-11-30): Claude es el que hace el tool calling; si su servicio se cae, cada
	// 20 s se revisa y se vuelve a levantar (sin la prueba inicial, para no gastar cupo de más).
	if os.Getenv("SIN_AUDITOR") != "1" {
		if script := filepath.Join(raiz, "auditor", "servicio.py"); existe(script) {
			go func() {
				time.Sleep(60 * time.Second)              // que termine de arrancar la primera vez
				for {
					time.Sleep(20 * time.Second)
					if !puertoAbierto(auditorPuerto) {
						anotar("auditor    no responde: lo vuelvo a levantar")
						lanzar("auditor", pythonAgente(), []string{script}, filepath.Join(raiz, "auditor"),
							append(comunes, "AUDITOR_PUERTO="+auditorPuerto, "AUDITOR_PRUEBA_INICIAL=0"))
						time.Sleep(30 * time.Second)
					}
				}
			}()
		}
	}
	var grupo sync.WaitGroup
	grupo.Add(2)
	// Desde el piloto del 2026-11-30 el tool calling lo hace SOLO Claude: Ollama/gemma no se levanta
	// (le quitaba CPU y RAM a Whisper). Para volver a la prueba sombra: SOMBRA=1 en .env.
	go func() {
		defer grupo.Done()
		if valor(env, "SOMBRA", "0") == "1" {
			levantarOllama(modelo)
		} else {
			anotar("ollama     no se levanta: el tool calling lo hace Claude (SOMBRA=1 en .env para la prueba sombra)")
		}
	}()
	go func() {
		defer grupo.Done()
		if puertoAbierto(navPuerto) {
			anotar("navegador  el puerto %s ya está ocupado: no lo lanzo", navPuerto)
			return
		}
		lanzar("navegador", pythonAgente(), []string{filepath.Join(raiz, "navegador", "servidor.py")},
			filepath.Join(raiz, "navegador"), append(comunes, "NAVEGADOR_PUERTO="+navPuerto,
				"PERFIL="+filepath.Join(datos, "perfil-navegador")))
	}()
	if err := levantarPostgres(pgPuerto); err != nil {
		anotar("postgres   NO arrancó: %v (mirá logs\\postgres.log)", err)
		return 1
	}
	if !puertoAbierto(waPuerto) {
		// Si compilar.ps1 dejó una versión nueva (porque whatsapp.exe estaba corriendo), se instala ahora
		if nuevo := filepath.Join(raiz, "whatsapp", "whatsapp.nuevo.exe"); existe(nuevo) {
			if err := os.Rename(nuevo, filepath.Join(raiz, "whatsapp", "whatsapp.exe")); err == nil {
				anotar("whatsapp   instalé la versión nueva (whatsapp.nuevo.exe)")
			}
		}
		lanzar("whatsapp", filepath.Join(raiz, "whatsapp", "whatsapp.exe"), nil, filepath.Join(raiz, "whatsapp"),
			[]string{"DATABASE_URL=" + dbURL + "?sslmode=disable", "MEDIA_DIR=" + media, "WHATSAPP_PUERTO=" + waPuerto,
				"USUARIO_JSON=" + filepath.Join(datos, "usuario.json"),
				"MIGRACIONES=" + filepath.Join(raiz, "db", "migraciones.sql")})
	} else {
		anotar("whatsapp   el puerto %s ya está ocupado: no lo lanzo", waPuerto)
	}
	if !puertoAbierto(apiPuerto) {
		lanzar("api", pythonAgente(), []string{filepath.Join(raiz, "api", "main.py")}, filepath.Join(raiz, "api"),
			append(comunes, "DATABASE_URL="+dbURL, "WHATSAPP_URL=http://127.0.0.1:"+waPuerto,
				"NAVEGADOR_URL=http://127.0.0.1:"+navPuerto, "OLLAMA_URL=http://127.0.0.1:11434", "LLM_MODELO="+modelo,
				"AUDITOR_URL=http://127.0.0.1:"+auditorPuerto,
				"API_PUERTO="+apiPuerto, "API_TOKEN="+env["API_TOKEN"], "ZONA="+valor(env, "ZONA", "America/Argentina/Buenos_Aires")))
	} else {
		anotar("api        el puerto %s ya está ocupado: no la lanzo", apiPuerto)
	}
	for _, s := range []struct{ nombre, u string }{{"whatsapp", "http://127.0.0.1:" + waPuerto + "/estado"},
		{"api", "http://127.0.0.1:" + apiPuerto + "/salud"}, {"navegador", "http://127.0.0.1:" + navPuerto + "/estado"}} {
		if esperarHTTP(s.u, 90*time.Second) {
			anotar("%-10s contesta", s.nombre)
		} else {
			anotar("%-10s NO contesta todavía (mirá logs\\%s.log)", s.nombre, s.nombre)
		}
	}
	grupo.Wait()

	// 3-6) el asistente de voz (calibración rápida, contactos, sin leer, ESPACIO...) en esta consola
	args := []string{filepath.Join(raiz, "voz", "asistente.py")}
	if *texto != "" {
		args = append(args, "--texto", *texto, "--confirmar", *confirmar, "--respuestas", *respuestas)
	}
	anotar("asistente  arrancando (ESPACIO para hablar, ESC para salir)")
	asistLog := archivoLog("asistente")
	defer asistLog.Close()
	c := exec.Command(pythonProyecto(), args...)
	c.Dir = proyecto
	c.Env = append(os.Environ(), "PYTHONUNBUFFERED=1", "PYTHONIOENCODING=utf-8", "API_URL=http://127.0.0.1:"+apiPuerto,
		"API_TOKEN="+env["API_TOKEN"])
	c.Stdin = os.Stdin
	c.Stdout = io.MultiWriter(os.Stdout, asistLog)
	c.Stderr = io.MultiWriter(os.Stderr, asistLog)
	codigo := 0
	if err := c.Start(); err != nil {
		anotar("asistente  no lo pude lanzar: %v", err)
		return 1
	}
	alJob(c.Process.Pid)
	if err := c.Wait(); err != nil {
		anotar("asistente  terminó: %v", err)
		codigo = 1
	}
	return codigo
}
