# Instalarea ContaHub pe server (mai mulți utilizatori, de pe orice dispozitiv)

ContaHub e o aplicație web. Se instalează o singură dată pe un server. Contabilii intră apoi din browser (calculator,
tabletă, telefon) la `https://contahub.firma.md`, fiecare cu contul și rolul lui. Datele stau într-o singură
bază PostgreSQL, deci toți văd aceleași documente în timp real.

## 1. Ce trebuie

- **Un server cu Linux** (Ubuntu 24.04): VPS la un furnizor din Moldova sau din UE, ori un calculator din birou
  pornit permanent. Pentru 1–10 utilizatori ajung 2 nuclee, 4 GB RAM și 40 GB disc.
- **Un domeniu** (de ex. `contahub.firma.md`), cu o înregistrare DNS `A` spre IP-ul serverului.
- **Porturile 80 și 443** deschise spre server. La un calculator din birou: redirecționare în router.

## 2. Instalarea (o singură dată)

Pe server, ca administrator:

```bash
curl -fsSL https://get.docker.com | sh
```
```bash
git clone https://github.com/Lorean20040912/C1L_ONG.git contahub && cd contahub
```
```bash
git checkout feature/schelet-aplicatie
```
```bash
cp deploy/env.prod.example .env && nano .env
```

În `.env` completați:
- domeniul (`DOMAIN`, `APP_BASE_URL`, `CORS_ORIGINS`);
- parolele și cheile, după comenzile scrise în fișier.

Lăsați `DEMO_EMAIL` gol: pe server nu se creează date demo. **Păstrați o copie a fișierului `.env`** într-un loc
sigur. Cheile de criptare nu se mai schimbă după pornire.

Porniți aplicația:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Caddy obține singur certificatul HTTPS (Let's Encrypt) în primul minut. Creați primul utilizator (parola se
cere de la tastatură):

```bash
docker compose exec api python -m app.create_user --email contabil@firma.md --name "Numele Prenumele"
```

## 3. Utilizatorii

1. Primul utilizator intră la `https://contahub.firma.md`. Creează **Baza nouă** (organizația, prin IDNO) și devine
   administratorul ei.
2. **Administrare → Utilizatori și drepturi → Adaugă**: e-mailul, numele, o parolă inițială și rolul. La prima intrare,
   utilizatorul își schimbă parola. Rolurile:
   - administrator;
   - contabil-șef;
   - contabil;
   - manager de proiect;
   - auditor (doar citire).
3. Același utilizator poate lucra în mai multe organizații (baze), cu roluri diferite.
4. Autentificarea în doi pași (cod din aplicația de pe telefon) se pornește din **Securitatea contului**.
   E recomandată pentru administrator și contabilul-șef.

Mai mulți utilizatori lucrează în același timp:
- documentele înregistrate se blochează la modificare;
- două salvări simultane ale aceluiași document sunt refuzate (versiunea documentului), nu se suprascriu;
- fiecare acțiune intră în jurnalul de audit (cine, când, ce).

## 4. Actualizarea

```bash
cd contahub && git pull
```
```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Migrările bazei rulează singure la pornire.

## 5. Copiile de siguranță

Serviciul `backup` face zilnic o copie a bazei în `backups/`. Copiile se păstrează `BACKUP_DAYS` zile.

- Copiați periodic dosarul `backups/` și fișierul `.env` pe alt calculator sau în cloud. O copie aflată pe același
  disc nu ajută dacă discul se strică.
- Restaurarea unei copii:

```bash
docker compose exec -T postgres pg_restore -U contahub -d contahub --clean < backups/contahub-2026-12-19_0300.dump
```

## 6. Varianta fără domeniu (doar în rețeaua biroului)

Pe un calculator din birou porniți aplicația cu `docker compose up -d --build`, fără fișierul `prod`. Colegii din
aceeași rețea intră la `http://IP-calculatorului:8080`.

În această variantă conexiunea nu e criptată. Folosiți-o doar în rețeaua internă, nu deschideți portul 8080 spre
internet.

Pentru acces din afara biroului fără port deschis există un VPN (de ex. WireGuard sau Tailscale). Calculatoarele
autorizate văd atunci serverul ca pe unul din rețeaua internă.
