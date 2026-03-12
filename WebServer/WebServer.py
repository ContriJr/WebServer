import socket
from pathlib import Path
from datetime import datetime
from urllib.parse import unquote
import re
import yaml
import sys
import logging

NAME = "Alessandro Contri"  # <-- Il tuo nome

# ==========================================
# GOAL 1 & 2: LETTURA CONFIGURAZIONE YAML E LOGGING
# ==========================================
config_path = Path(__file__).with_name("server_config.yaml")

try:
    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
except FileNotFoundError:
    print(f"[ERRORE CRITICO] Il file di configurazione non e' stato trovato!")
    print(f"-> Crealo o spostalo esattamente qui: {config_path}")
    sys.exit(1)
except yaml.YAMLError as e:
    print(f"[ERRORE] YAML formattato male. Dettagli: {e}")
    sys.exit(1)

# Estrazione Configurazione Server
try:
    HOST = config["server"]["host"]
    PORT = config["server"]["port"]
    MAX_CONN = config["server"]["max_connections"]
    
    STATIC_DIR = Path(__file__).parent / config["static_dir"].strip("./")
    
    # Trasformiamo la lista di routes in un dizionario per una ricerca piu' veloce
    ROUTES = {route["path"]: route["file"] for route in config.get("routes", [])}
    MIME_TYPES = config.get("mime_types", {})
    ERROR_PAGES = config.get("error_pages", {})
    
    LOG_LEVEL_STR = config["logging"]["level"].upper()
    LOG_FILE = config["logging"]["file"]
except KeyError as e:
    print(f"[ERRORE] Manca una configurazione obbligatoria nel file YAML: {e}")
    sys.exit(1)

# ==========================================
# GOAL 2: SETUP DEL LOGGING AVANZATO
# ==========================================
# Mappiamo la stringa "INFO" o "DEBUG" nel valore reale della libreria logging
log_level = getattr(logging, LOG_LEVEL_STR, logging.INFO)

# Configuriamo il logger di Python per scrivere su file (server.log)
logging.basicConfig(
    filename=Path(__file__).with_name(LOG_FILE),
    level=log_level,
    format="%(asctime)s - %(levelname)s - %(message)s",
    encoding="utf-8"
)

# Manteniamo anche i log in memoria per la nostra pagina /logs
MAX_LOGS = 200
memory_logs = []

def add_log(msg: str, level: str = "INFO"):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{level}] {msg}"
    print(line) # Stampa nel terminale
    memory_logs.append(line)
    if len(memory_logs) > MAX_LOGS:
        del memory_logs[0:len(memory_logs) - MAX_LOGS]
    
    # Scrive anche nel file .log configurato nel YAML
    if level == "INFO": logging.info(msg)
    elif level == "WARNING": logging.warning(msg)
    elif level == "ERROR": logging.error(msg)
    else: logging.debug(msg)

# ==========================================
# FUNZIONI HTTP
# ==========================================
def http_response(status: str, content_type: str, body_bytes: bytes) -> bytes:
    header = (
        f"HTTP/1.1 {status}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body_bytes)}\r\n"
        "Connection: close\r\n"
        "\r\n"
    ).encode("utf-8")
    return header + body_bytes

def build_main_page(base_html: str, full_name: str) -> str:
    parts = full_name.strip().split()
    if not parts:
        nome, cognome = "Nome", "Cognome"
    elif len(parts) == 1:
        nome, cognome = parts[0], ""
    else:
        nome, cognome = parts[0], " ".join(parts[1:])

    pattern = r"(<h1\b[^>]*>).*?(<span\b[^>]*>).*?(</span>).*?(</h1>)"
    m = re.search(pattern, base_html, flags=re.IGNORECASE | re.DOTALL)
    if m:
        if cognome: replacement = f"{m.group(1)}{nome} {m.group(2)}{cognome}{m.group(3)}{m.group(4)}"
        else: replacement = f"{m.group(1)}{nome}{m.group(4)}"
        return re.sub(pattern, replacement, base_html, count=1, flags=re.IGNORECASE | re.DOTALL)
    return base_html

# ==========================================
# AVVIO SERVER
# ==========================================
server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

try:
    server_socket.bind((HOST, PORT)) # GOAL 1: Bind dinamico
    server_socket.listen(MAX_CONN)   # GOAL 2: Max Connections dal YAML
except Exception as e:
    add_log(f"Impossibile avviare il server: {e}", "ERROR")
    sys.exit(1)

add_log(f"[INFO] Server avviato con configurazione esterna YAML", "INFO")
add_log(f"[INFO] In ascolto su http://{HOST if HOST != '0.0.0.0' else '127.0.0.1'}:{PORT}", "INFO")

try:
    while True:
        client_socket, address = server_socket.accept()
        data = client_socket.recv(4096).decode("utf-8", errors="replace")
        if not data:
            client_socket.close()
            continue

        first_line = data.splitlines()[0]
        parts = first_line.split(" ")
        method = parts[0] if len(parts) > 0 else ""
        path = unquote(parts[1]) if len(parts) > 1 else "/"

        add_log(f"Richiesta da {address[0]}:{address[1]} -> {first_line}", "INFO")

        if method != "GET":
            resp = http_response("405 Method Not Allowed", "text/plain", b"Solo GET supportato")
        
        # Pagina Log Dinamica
        elif path == "/logs":
            logs_html = "\n".join([f"<div class='log-entry'>{log}</div>" for log in memory_logs])
            body_str = (
                "<!DOCTYPE html><html lang='it'><head><meta charset='UTF-8'><title>Log Server</title>"
                "<style>body{background:#0d0d0d;color:#fff;font-family:monospace;padding:20px;}"
                ".log-entry{padding:8px;border-bottom:1px solid #333;}</style></head><body>"
                "<h2>Archivio Log</h2><a href='/' style='color:#00ff9d'>Torna alla home</a><br><br>"
                f"<div style='border:1px solid #333;padding:10px'>{logs_html}</div></body></html>"
            )
            resp = http_response("200 OK", "text/html", body_str.encode("utf-8"))
        
        # ==========================================
        # GOAL 2: ROUTING DINAMICO E FILE STATICI
        # ==========================================
        else:
            # 1. Controlla se la rotta e' tra quelle configurate
            if path in ROUTES:
                target_filename = ROUTES[path]
                file_path = STATIC_DIR / target_filename
            else:
                # 2. Altrimenti cerca il file in /public
                file_path = STATIC_DIR / path.lstrip("/")

            # 3. Controlla se il file esiste
            if file_path.exists() and file_path.is_file():
                ext = file_path.suffix.lower()
                content_type = MIME_TYPES.get(ext, "application/octet-stream")
                
                body_bytes = file_path.read_bytes()

                # Applica la sostituzione del nome se e' index.html
                if ext == ".html" and "index.html" in file_path.name:
                    html_str = body_bytes.decode('utf-8', errors='ignore')
                    html_str = build_main_page(html_str, NAME)
                    body_bytes = html_str.encode('utf-8')

                resp = http_response("200 OK", content_type, body_bytes)
            
            else:
                # 404 PERSONALIZZATO DAL YAML
                add_log(f"Pagina non trovata: {path}", "WARNING")
                error_404_file = ERROR_PAGES.get(404)
                if error_404_file and (STATIC_DIR / error_404_file).exists():
                    body_bytes = (STATIC_DIR / error_404_file).read_bytes()
                else:
                    body_bytes = b"<h1>404 - Pagina non trovata nel sistema.</h1>"
                
                resp = http_response("404 Not Found", "text/html", body_bytes)

        client_socket.sendall(resp)
        client_socket.close()

except KeyboardInterrupt:
    print("\nSpegnimento del server...")
finally:
    server_socket.close()