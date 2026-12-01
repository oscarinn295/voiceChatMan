// whatsapp: servicio que habla con WhatsApp usando whatsmeow. Se vincula como un "dispositivo
// vinculado" (igual que WhatsApp Web: se escanea un QR desde el teléfono una sola vez).
//
// Qué hace:
//   - Guarda en PostgreSQL los mensajes que llegan y los del historial (solo texto y datos, más el
//     mensaje "crudo" para poder bajar un audio o una foto DESPUÉS, cuando alguien lo pida).
//     Los audios que llegan en vivo sí se bajan al toque a MEDIA_DIR (para escucharlos rápido).
//   - Lee la libreta de contactos (como están agendados en el teléfono, el nombre propio de cada
//     uno y el de empresa) y los grupos.
//   - Pide más historial de UN chat por vez al teléfono (on-demand history sync), cuando la API se
//     lo pide (la API lo hace lento a propósito, con pausas largas).
//   - Expone una API HTTP mínima en 127.0.0.1:8080 que usa SOLO la API principal (api/main.py).
//
// Lo que NO hace: mandar mensajes de texto. Eso va por el navegador (WhatsApp Web, con ritmo humano)
// y pasa por los límites anti-envío-masivo de la API y del navegador. Acá solo quedan los archivos
// (audios y reenvíos de fotos/documentos), también con un destinatario por pedido.
//
// Variables: DATABASE_URL (postgres://...), MEDIA_DIR, WHATSAPP_PUERTO (8080), MIGRACIONES (ruta de
// db\migraciones.sql; por defecto ..\db\migraciones.sql al lado del .exe).
package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"

	_ "github.com/lib/pq"
	"github.com/skip2/go-qrcode"
	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/store/sqlstore"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
	waLog "go.mau.fi/whatsmeow/util/log"
	"google.golang.org/protobuf/proto"
)

var (
	cli   *whatsmeow.Client
	db    *sql.DB
	qrMu  sync.Mutex
	qrCod string // último código QR para vincular (vacío si ya está vinculado)
	media = envOr("MEDIA_DIR", "media")
)

// Del historial solo guardamos la última semana (lo pidió el usuario: liviano y prudente)
const diasDeHistorial = 7

const insertar = `INSERT INTO mensajes (id, chat_jid, remitente_jid, de_mi, tipo, texto, archivo, fecha, leido, segundos, crudo)
VALUES ($1, $2, $3, $4, $5, $6, NULLIF($7, ''), $8, $9, NULLIF($10, 0), $11)
ON CONFLICT (id) DO UPDATE SET crudo = COALESCE(mensajes.crudo, EXCLUDED.crudo),
                               segundos = COALESCE(mensajes.segundos, EXCLUDED.segundos)`

func envOr(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

func main() {
	ctx := context.Background()
	url := os.Getenv("DATABASE_URL")
	var err error
	if media, err = filepath.Abs(media); err != nil {
		log.Fatal(err)
	}
	if err = os.MkdirAll(media, 0o755); err != nil {
		log.Fatal(err)
	}
	if db, err = sql.Open("postgres", url); err != nil {
		log.Fatal(err)
	}
	if err := migrar(ctx); err != nil {
		log.Println("ojo, no pude aplicar migraciones.sql:", err)
	}
	contenedor, err := sqlstore.New(ctx, "postgres", url, waLog.Stdout("DB", "WARN", true))
	if err != nil {
		log.Fatal("base de datos: ", err)
	}
	dispositivo, err := contenedor.GetFirstDevice(ctx)
	if err != nil {
		log.Fatal(err)
	}
	cli = whatsmeow.NewClient(dispositivo, waLog.Stdout("WA", "INFO", true))
	cli.AddEventHandler(alRecibir)

	if cli.Store.ID == nil { // todavía no vinculado: pedir QR
		qrChan, err := cli.GetQRChannel(ctx)
		if err != nil {
			log.Fatal(err)
		}
		go func() {
			for evt := range qrChan {
				qrMu.Lock()
				if evt.Event == "code" {
					qrCod = evt.Code
				} else {
					qrCod = ""
				}
				qrMu.Unlock()
				log.Println("vinculación:", evt.Event, "(el QR se ve en http://127.0.0.1:8000/whatsapp/qr)")
			}
		}()
	}
	if err := cli.Connect(); err != nil {
		log.Fatal(err)
	}

	rutas()
	puerto := envOr("WHATSAPP_PUERTO", "8080")
	log.Println("whatsapp escuchando en 127.0.0.1:" + puerto)
	log.Fatal(http.ListenAndServe("127.0.0.1:"+puerto, nil))
}

// migrar: aplica db\migraciones.sql (la API hace lo mismo; el candado evita que se pisen).
func migrar(ctx context.Context) error {
	ruta := os.Getenv("MIGRACIONES")
	if ruta == "" {
		exe, _ := os.Executable()
		ruta = filepath.Join(filepath.Dir(exe), "..", "db", "migraciones.sql")
	}
	texto, err := os.ReadFile(ruta)
	if err != nil {
		return err
	}
	c, err := db.Conn(ctx)
	if err != nil {
		return err
	}
	defer c.Close()
	if _, err := c.ExecContext(ctx, "SELECT pg_advisory_lock(424242)"); err != nil {
		return err
	}
	defer c.ExecContext(ctx, "SELECT pg_advisory_unlock(424242)")
	_, err = c.ExecContext(ctx, string(texto))
	return err
}

// ---------- mensajes que llegan ----------

// numeroReal: WhatsApp a veces identifica a las personas con un "LID" anónimo; si se conoce el
// número de teléfono, se usa ese (así coincide con los contactos cargados).
func numeroReal(ctx context.Context, j types.JID) types.JID {
	if j.Server == types.HiddenUserServer {
		if pn, err := cli.Store.LIDs.GetPNForLID(ctx, j); err == nil && !pn.IsEmpty() {
			return pn
		}
	}
	return j.ToNonAD()
}

func alRecibir(evt any) {
	switch v := evt.(type) {
	case *events.LoggedOut:
		log.Println("WhatsApp cerró la sesión: hay que volver a vincular (borrar la sesión y reiniciar)")
	case *events.Message:
		guardar(v, v.Info.IsFromMe, true)
	case *events.HistorySync:
		guardarHistorial(v)
	case *events.Connected, *events.PushNameSetting:
		guardarUsuario()
	}
}

// guardarUsuario: el nombre de la cuenta vinculada (para el saludo "Hola <nombre>") en USUARIO_JSON.
func guardarUsuario() {
	ruta := os.Getenv("USUARIO_JSON")
	if ruta == "" || cli.Store.ID == nil {
		return
	}
	b, _ := json.MarshalIndent(map[string]string{"nombre": cli.Store.PushName, "numero": cli.Store.ID.User,
		"actualizado": time.Now().Format(time.RFC3339)}, "", "  ")
	os.MkdirAll(filepath.Dir(ruta), 0o755)
	if err := os.WriteFile(ruta, b, 0o644); err != nil {
		log.Println("no pude guardar", ruta, err)
	}
}

// guardar: un mensaje a la base. bajarAudio = true solo para los que llegan en vivo.
func guardar(m *events.Message, leido bool, bajarAudio bool) {
	ctx := context.Background()
	tipo, texto, ext := "otro", "", ""
	segundos := 0
	var descargable whatsmeow.DownloadableMessage
	msg := m.Message
	switch {
	case msg.GetConversation() != "":
		tipo, texto = "texto", msg.GetConversation()
	case msg.GetExtendedTextMessage() != nil:
		tipo, texto = "texto", msg.GetExtendedTextMessage().GetText()
	case msg.GetAudioMessage() != nil:
		tipo, ext, descargable = "audio", ".ogg", msg.GetAudioMessage()
		segundos = int(msg.GetAudioMessage().GetSeconds())
	case msg.GetImageMessage() != nil:
		tipo, texto = "imagen", msg.GetImageMessage().GetCaption()
	case msg.GetVideoMessage() != nil:
		tipo, texto = "video", msg.GetVideoMessage().GetCaption()
		segundos = int(msg.GetVideoMessage().GetSeconds())
	case msg.GetDocumentMessage() != nil:
		tipo, texto = "documento", msg.GetDocumentMessage().GetFileName()
	default:
		return // reacciones, estados, avisos del sistema: no se guardan
	}
	crudo, _ := proto.Marshal(msg) // para bajar el archivo después, a pedido
	archivo := ""
	if bajarAudio && descargable != nil {
		if datos, err := cli.Download(ctx, descargable); err == nil {
			archivo = filepath.Join(media, string(m.Info.ID)+ext)
			if err := os.WriteFile(archivo, datos, 0o644); err != nil {
				log.Println("no pude guardar el audio:", err)
				archivo = ""
			}
		} else {
			log.Println("no pude bajar el audio", m.Info.ID, err)
		}
	}
	chat := numeroReal(ctx, m.Info.Chat)
	remitente := numeroReal(ctx, m.Info.Sender)
	if _, err := db.Exec(insertar, string(m.Info.ID), chat.String(), remitente.String(), m.Info.IsFromMe,
		tipo, texto, archivo, m.Info.Timestamp, leido, segundos, crudo); err != nil {
		log.Println("no pude guardar el mensaje:", err)
	}
}

// guardarHistorial: lo que manda el teléfono al vincular y cuando se le pide más (ON_DEMAND).
// Solo la última semana. Los "sin leer" de cada chat quedan como no leídos.
func guardarHistorial(h *events.HistorySync) {
	ctx := context.Background()
	desde := time.Now().AddDate(0, 0, -diasDeHistorial)
	n := 0
	for _, conv := range h.Data.GetConversations() {
		chatJID, err := types.ParseJID(conv.GetID())
		if err != nil || chatJID.Server == types.BroadcastServer || chatJID.Server == types.NewsletterServer {
			continue
		}
		chat := numeroReal(ctx, chatJID)
		nombre := conv.GetName()
		if nombre == "" {
			nombre = conv.GetDisplayName()
		}
		db.Exec(`INSERT INTO chats (jid, nombre, sin_leer, actualizado) VALUES ($1, NULLIF($2, ''), $3, now())
		         ON CONFLICT (jid) DO UPDATE SET nombre = COALESCE(EXCLUDED.nombre, chats.nombre),
		         sin_leer = EXCLUDED.sin_leer, actualizado = now()`, chat.String(), nombre, conv.GetUnreadCount())

		var evs []*events.Message
		for _, hm := range conv.GetMessages() {
			ev, err := cli.ParseWebMessage(chatJID, hm.GetMessage())
			if err != nil || ev.Info.Timestamp.Before(desde) {
				continue
			}
			evs = append(evs, ev)
		}
		// del más nuevo al más viejo: los primeros "sin_leer" recibidos quedan como no leídos
		sort.Slice(evs, func(i, j int) bool { return evs[i].Info.Timestamp.After(evs[j].Info.Timestamp) })
		sinLeer := int(conv.GetUnreadCount())
		for _, ev := range evs {
			leido := true
			if !ev.Info.IsFromMe && sinLeer > 0 {
				leido = false
				sinLeer--
			}
			guardar(ev, leido, false)
			n++
		}
	}
	log.Printf("historial (%s): %d mensajes de la última semana guardados", h.Data.GetSyncType().String(), n)
}

// ---------- API HTTP ----------

type pedidoArchivo struct {
	JID       string `json:"jid"`
	Archivo   string `json:"archivo"`
	Tipo      string `json:"tipo"` // audio, imagen, video, documento
	Texto     string `json:"texto"`
	Reenviado bool   `json:"reenviado"`
}

type pedidoLeido struct {
	Chat     string `json:"chat"`
	Mensajes []struct {
		ID        string `json:"id"`
		Remitente string `json:"remitente"`
	} `json:"mensajes"`
}

type pedidoBorrar struct {
	Chat string `json:"chat"`
	ID   string `json:"id"`
}

type pedidoHistorial struct {
	Chat     string `json:"chat"`
	Cantidad int    `json:"cantidad"`
}

type pedidoDescargar struct {
	ID string `json:"id"`
}

// manejar: todas las respuestas son {"ok": true, "resultado": ...} o {"ok": false, "error": "..."}
func manejar(ruta string, f func(r *http.Request) (any, error)) {
	http.HandleFunc(ruta, func(w http.ResponseWriter, r *http.Request) {
		res, err := f(r)
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		if err != nil {
			w.WriteHeader(http.StatusBadRequest)
			json.NewEncoder(w).Encode(map[string]any{"ok": false, "error": err.Error()})
			return
		}
		json.NewEncoder(w).Encode(map[string]any{"ok": true, "resultado": res})
	})
}

func leer[T any](r *http.Request) (T, error) {
	var v T
	err := json.NewDecoder(r.Body).Decode(&v)
	return v, err
}

func vinculado() error {
	if cli.Store.ID == nil {
		return fmt.Errorf("WhatsApp no está vinculado: escaneá el QR en http://127.0.0.1:8000/whatsapp/qr")
	}
	return nil
}

func enviar(ctx context.Context, jid types.JID, msg *waE2E.Message, tipo, texto, archivo string) (any, error) {
	if err := vinculado(); err != nil {
		return nil, err
	}
	resp, err := cli.SendMessage(ctx, jid, msg)
	if err != nil {
		return nil, err
	}
	yo := cli.Store.ID.ToNonAD().String()
	if _, err := db.Exec(insertar, string(resp.ID), jid.String(), yo, true, tipo, texto, archivo, resp.Timestamp, true, 0, nil); err != nil {
		log.Println("no pude guardar el mensaje enviado:", err)
	}
	return map[string]string{"id": string(resp.ID)}, nil
}

// dentroDeMedia: solo se mandan archivos de la carpeta media (nunca cualquier archivo de la PC)
func dentroDeMedia(ruta string) (string, error) {
	abs, err := filepath.Abs(ruta)
	if err != nil {
		return "", err
	}
	if rel, err := filepath.Rel(media, abs); err != nil || strings.HasPrefix(rel, "..") {
		return "", fmt.Errorf("el archivo tiene que estar en %s", media)
	}
	return abs, nil
}

func rutas() {
	http.HandleFunc("/qr", func(w http.ResponseWriter, r *http.Request) {
		qrMu.Lock()
		c := qrCod
		qrMu.Unlock()
		if c == "" {
			http.Error(w, "no hay QR: ya está vinculado, o todavía no llegó (o venció: reiniciar el servicio)", http.StatusNotFound)
			return
		}
		png, err := qrcode.Encode(c, qrcode.Medium, 320)
		if err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		w.Header().Set("Content-Type", "image/png")
		w.Write(png)
	})

	manejar("/estado", func(r *http.Request) (any, error) {
		numero := ""
		if cli.Store.ID != nil {
			numero = cli.Store.ID.User
		}
		return map[string]any{"conectado": cli.IsConnected(), "vinculado": cli.Store.ID != nil, "numero": numero,
			"nombre": cli.Store.PushName}, nil
	})

	// /contactos: TODA la libreta. agendado = como está guardado en el teléfono, nombre_pila = el
	// nombre de pila agendado, nombre_propio = el que se puso la persona, empresa = cuenta de empresa.
	// Se suman los chats del historial que no están en la libreta (con el nombre que trae el historial).
	manejar("/contactos", func(r *http.Request) (any, error) {
		lista := []map[string]any{}
		vistos := map[string]bool{}
		if cli.Store.ID != nil {
			todos, err := cli.Store.Contacts.GetAllContacts(r.Context())
			if err != nil {
				return nil, err
			}
			for jid, c := range todos {
				j := numeroReal(r.Context(), jid)
				if j.Server != types.DefaultUserServer || vistos[j.String()] {
					continue
				}
				vistos[j.String()] = true
				lista = append(lista, map[string]any{"jid": j.String(), "agendado": c.FullName, "nombre_pila": c.FirstName,
					"nombre_propio": c.PushName, "empresa": c.BusinessName, "es_grupo": false})
			}
		}
		filas, err := db.QueryContext(r.Context(), `SELECT jid, coalesce(nombre, '') FROM chats`)
		if err == nil {
			defer filas.Close()
			for filas.Next() {
				var jid, nombre string
				if filas.Scan(&jid, &nombre) == nil && !vistos[jid] {
					vistos[jid] = true
					lista = append(lista, map[string]any{"jid": jid, "agendado": "", "nombre_pila": "", "nombre_propio": "",
						"empresa": "", "nombre_historial": nombre, "es_grupo": strings.HasSuffix(jid, "@g.us")})
				}
			}
		}
		return lista, nil
	})

	manejar("/grupos", func(r *http.Request) (any, error) {
		if err := vinculado(); err != nil {
			return nil, err
		}
		grupos, err := cli.GetJoinedGroups(r.Context())
		if err != nil {
			return nil, err
		}
		lista := []map[string]any{}
		for _, g := range grupos {
			lista = append(lista, map[string]any{"jid": g.JID.String(), "nombre": g.Name, "participantes": len(g.Participants)})
		}
		return lista, nil
	})

	// /historial: le pide al teléfono hasta "cantidad" mensajes anteriores al más viejo que ya
	// tenemos de ESE chat (uno solo por pedido). La respuesta llega sola, como HistorySync ON_DEMAND.
	manejar("/historial", func(r *http.Request) (any, error) {
		p, err := leer[pedidoHistorial](r)
		if err != nil {
			return nil, err
		}
		if err := vinculado(); err != nil {
			return nil, err
		}
		chat, err := types.ParseJID(p.Chat)
		if err != nil {
			return nil, err
		}
		if p.Cantidad <= 0 || p.Cantidad > 50 {
			p.Cantidad = 50 // lo que recomienda whatsmeow por pedido
		}
		var id string
		var deMi bool
		var fecha time.Time
		err = db.QueryRowContext(r.Context(), `SELECT id, de_mi, fecha FROM mensajes WHERE chat_jid = $1
		                                     ORDER BY fecha ASC LIMIT 1`, chat.String()).Scan(&id, &deMi, &fecha)
		if err != nil {
			return nil, fmt.Errorf("no tengo ningún mensaje de ese chat para pedir lo anterior")
		}
		info := &types.MessageInfo{MessageSource: types.MessageSource{Chat: chat, IsFromMe: deMi},
			ID: types.MessageID(id), Timestamp: fecha}
		if _, err := cli.SendPeerMessage(r.Context(), cli.BuildHistorySyncRequest(info, p.Cantidad)); err != nil {
			return nil, err
		}
		return map[string]any{"pedido": true, "chat": chat.String(), "antes_de": fecha}, nil
	})

	// /descargar: baja el archivo de un mensaje guardado (con el mensaje crudo) a la carpeta media.
	manejar("/descargar", func(r *http.Request) (any, error) {
		p, err := leer[pedidoDescargar](r)
		if err != nil {
			return nil, err
		}
		if err := vinculado(); err != nil {
			return nil, err
		}
		var crudo []byte
		var tipo string
		var archivo sql.NullString
		if err := db.QueryRowContext(r.Context(), `SELECT crudo, tipo, archivo FROM mensajes WHERE id = $1`, p.ID).
			Scan(&crudo, &tipo, &archivo); err != nil {
			return nil, fmt.Errorf("no encuentro el mensaje %s", p.ID)
		}
		if archivo.Valid && archivo.String != "" {
			if _, err := os.Stat(archivo.String); err == nil {
				return map[string]string{"archivo": archivo.String}, nil
			}
		}
		if len(crudo) == 0 {
			return nil, fmt.Errorf("ese mensaje no tiene guardado el original: no se puede bajar")
		}
		msg := &waE2E.Message{}
		if err := proto.Unmarshal(crudo, msg); err != nil {
			return nil, err
		}
		datos, err := cli.DownloadAny(r.Context(), msg)
		if err != nil {
			return nil, err
		}
		ext := map[string]string{"audio": ".ogg", "imagen": ".jpg", "video": ".mp4"}[tipo]
		if tipo == "documento" {
			ext = filepath.Ext(msg.GetDocumentMessage().GetFileName())
		}
		ruta := filepath.Join(media, p.ID+ext)
		if err := os.WriteFile(ruta, datos, 0o644); err != nil {
			return nil, err
		}
		db.Exec(`UPDATE mensajes SET archivo = $1 WHERE id = $2`, ruta, p.ID)
		return map[string]string{"archivo": ruta}, nil
	})

	manejar("/enviar_archivo", func(r *http.Request) (any, error) {
		p, err := leer[pedidoArchivo](r)
		if err != nil {
			return nil, err
		}
		jid, err := types.ParseJID(p.JID)
		if err != nil {
			return nil, err
		}
		ruta, err := dentroDeMedia(p.Archivo)
		if err != nil {
			return nil, err
		}
		tipoMedia, ok := map[string]whatsmeow.MediaType{"audio": whatsmeow.MediaAudio, "imagen": whatsmeow.MediaImage,
			"video": whatsmeow.MediaVideo, "documento": whatsmeow.MediaDocument}[p.Tipo]
		if !ok {
			return nil, fmt.Errorf("tipo desconocido: %q", p.Tipo)
		}
		if p.Tipo == "audio" && !strings.EqualFold(filepath.Ext(ruta), ".ogg") {
			// WhatsApp quiere las notas de voz en OGG/Opus: se convierte con ffmpeg
			salida := filepath.Join(os.TempDir(), fmt.Sprintf("linkgestion-audio-%d.ogg", time.Now().UnixNano()))
			defer os.Remove(salida)
			if out, err := exec.Command("ffmpeg", "-y", "-loglevel", "error", "-i", ruta, "-ac", "1", "-ar", "48000",
				"-c:a", "libopus", "-b:a", "32k", salida).CombinedOutput(); err != nil {
				return nil, fmt.Errorf("ffmpeg: %v %s", err, out)
			}
			ruta = salida
		}
		datos, err := os.ReadFile(ruta)
		if err != nil {
			return nil, err
		}
		if err := vinculado(); err != nil {
			return nil, err
		}
		up, err := cli.Upload(r.Context(), datos, tipoMedia)
		if err != nil {
			return nil, err
		}
		var ci *waE2E.ContextInfo
		if p.Reenviado {
			ci = &waE2E.ContextInfo{IsForwarded: proto.Bool(true), ForwardingScore: proto.Uint32(1)}
		}
		mime := http.DetectContentType(datos)
		msg := &waE2E.Message{}
		switch p.Tipo {
		case "audio":
			msg.AudioMessage = &waE2E.AudioMessage{URL: proto.String(up.URL), DirectPath: proto.String(up.DirectPath),
				MediaKey: up.MediaKey, Mimetype: proto.String("audio/ogg; codecs=opus"), FileEncSHA256: up.FileEncSHA256,
				FileSHA256: up.FileSHA256, FileLength: proto.Uint64(up.FileLength), PTT: proto.Bool(true), ContextInfo: ci}
		case "imagen":
			msg.ImageMessage = &waE2E.ImageMessage{URL: proto.String(up.URL), DirectPath: proto.String(up.DirectPath),
				MediaKey: up.MediaKey, Mimetype: proto.String(mime), FileEncSHA256: up.FileEncSHA256,
				FileSHA256: up.FileSHA256, FileLength: proto.Uint64(up.FileLength), Caption: proto.String(p.Texto), ContextInfo: ci}
		case "video":
			msg.VideoMessage = &waE2E.VideoMessage{URL: proto.String(up.URL), DirectPath: proto.String(up.DirectPath),
				MediaKey: up.MediaKey, Mimetype: proto.String("video/mp4"), FileEncSHA256: up.FileEncSHA256,
				FileSHA256: up.FileSHA256, FileLength: proto.Uint64(up.FileLength), Caption: proto.String(p.Texto), ContextInfo: ci}
		case "documento":
			nombre := filepath.Base(p.Archivo)
			msg.DocumentMessage = &waE2E.DocumentMessage{URL: proto.String(up.URL), DirectPath: proto.String(up.DirectPath),
				MediaKey: up.MediaKey, Mimetype: proto.String(mime), FileEncSHA256: up.FileEncSHA256,
				FileSHA256: up.FileSHA256, FileLength: proto.Uint64(up.FileLength), FileName: proto.String(nombre),
				Title: proto.String(nombre), ContextInfo: ci}
		}
		return enviar(r.Context(), jid, msg, p.Tipo, p.Texto, p.Archivo)
	})

	manejar("/marcar_leido", func(r *http.Request) (any, error) {
		p, err := leer[pedidoLeido](r)
		if err != nil {
			return nil, err
		}
		if err := vinculado(); err != nil {
			return nil, err
		}
		chat, err := types.ParseJID(p.Chat)
		if err != nil {
			return nil, err
		}
		porRemitente := map[string][]types.MessageID{}
		for _, m := range p.Mensajes {
			porRemitente[m.Remitente] = append(porRemitente[m.Remitente], types.MessageID(m.ID))
		}
		for rem, ids := range porRemitente {
			remitente, _ := types.ParseJID(rem)
			if err := cli.MarkRead(r.Context(), ids, time.Now(), chat, remitente); err != nil {
				return nil, err
			}
		}
		return map[string]int{"marcados": len(p.Mensajes)}, nil
	})

	manejar("/borrar", func(r *http.Request) (any, error) {
		p, err := leer[pedidoBorrar](r)
		if err != nil {
			return nil, err
		}
		if err := vinculado(); err != nil {
			return nil, err
		}
		chat, err := types.ParseJID(p.Chat)
		if err != nil {
			return nil, err
		}
		// "Borrar para todos": WhatsApp solo lo permite durante unos 2 días después de mandarlo
		if _, err := cli.SendMessage(r.Context(), chat, cli.BuildRevoke(chat, types.EmptyJID, types.MessageID(p.ID))); err != nil {
			return nil, err
		}
		db.Exec(`UPDATE mensajes SET tipo = 'borrado' WHERE id = $1`, p.ID)
		return map[string]bool{"borrado": true}, nil
	})
}
