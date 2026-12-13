# Kodeerib kõik FullHD-st suuremad videod 1080p-ks (H.265) ja asendab originaalid.
# Esmalt kuivkäivitus: näitab ülevaadet ja mida tehtaks. Faile muudetakse alles pärast "jah" kinnitust.
# Kasutus: python "4k video files to 1080p.py" [kaust]   (vaikimisi praegune kaust)
# Vajab ffmpeg'i ja ffprobe'i: winget install ffmpeg
import os, sys, json, shutil, ctypes, subprocess
from collections import defaultdict

JUUR = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
LAIENDID = {".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".avi"}
KLASSID = ["<=720p", "1080p", "1440p", "4K+", "viga"]
SUURED = {"1440p", "4K+"}  # need, mis on suuremad kui FullHD ja kodeeritakse
VF = "scale='if(gt(iw,ih),-2,1080)':'if(gt(iw,ih),1080,-2)'"  # lühem külg 1080
VIDEO = ["-c:v", "libx265", "-crf", "24", "-preset", "medium", "-tag:v", "hvc1",
         "-x265-params", "log-level=error"]
HINNANG_MBPS = 6  # oletatav bitikiirus pärast kodeerimist, ainult säästu hinnanguks
GB = 1024 ** 3


def probe(tee):  # faili info; kui faili ei saa lugeda, jääb lyhem 0
    info = {"lyhem": 0, "kestus": 0.0, "suurus": 0, "aac": True, "lisavood": False}
    cmd = ["ffprobe", "-v", "error", "-show_entries",
           "stream=codec_type,codec_name,width,height:format=duration", "-of", "json", tee]
    try:
        info["suurus"] = os.path.getsize(tee)
        d = json.loads(subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout)
        voogud = d["streams"]
        v = next(s for s in voogud if s["codec_type"] == "video")
        info.update(lyhem=min(v["width"], v["height"]), kestus=float(d["format"]["duration"]),
                    aac=all(s.get("codec_name") == "aac" for s in voogud if s["codec_type"] == "audio"),
                    # voogud, mida ei kopeerita: lisavideod, andmed (GPS, ajakood), subtiitrid
                    lisavood=any(s is not v and s["codec_type"] != "audio" for s in voogud))
    except Exception:
        pass
    return info


def klass(v):  # lühema külje järgi, et püstised telefonivideod oleks õigesti
    s = v["lyhem"]
    if not s or v["kestus"] <= 0: return "viga"
    if s <= 720:  return "<=720p"
    if s <= 1080: return "1080p"
    if s <= 1440: return "1440p"
    return "4K+"


def kopeeri_ajad(allikas, siht):  # muutmis- ja loomisaeg originaalilt uuele failile
    st = os.stat(allikas)
    os.utime(siht, ns=(st.st_atime_ns, st.st_mtime_ns))
    if os.name == "nt":  # loomisaega saab Windowsis muuta ainult WinAPI kaudu
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = ctypes.c_void_p
        h = ctypes.c_void_p(k32.CreateFileW(siht, 0x100, 0, None, 3, 0, None))  # atribuutide muutmiseks
        aeg = ctypes.c_uint64(st.st_birthtime_ns // 100 + 116444736000000000)  # 100 ns sammud alates 1601
        ok = k32.SetFileTime(h, ctypes.byref(aeg), None, None)
        k32.CloseHandle(h)
        if not ok:
            raise OSError("loomisaega ei õnnestunud seada")


for prog in ("ffmpeg", "ffprobe"):
    if not shutil.which(prog):
        sys.exit(f"{prog} puudub. Paigalda ffmpeg (nt: winget install ffmpeg) ja ava uus terminal.")
if not os.path.isdir(JUUR):
    sys.exit(f"Kausta ei leitud: {JUUR}")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # erimärgid failinimedes ei peata skripti
rel = lambda tee: os.path.relpath(tee, JUUR)

# 1) Kuivkäivitus: uuri kõik videod läbi ja otsusta, mida igaühega tehtaks. Midagi ei muudeta.
failid = sorted(os.path.join(k, n) for k, _, nimed in os.walk(JUUR) for n in nimed
                if os.path.splitext(n)[1].lower() in LAIENDID)
ajutised = [rel(t) for t in failid if t.lower().endswith(".tmp.mp4")]  # katkestatud kodeerimise jäägid
failid = [t for t in failid if not t.lower().endswith(".tmp.mp4")]
print(f"Kaust: {JUUR}\nLeitud {len(failid)} videofaili, analüüsin...")

videod = []
for i, tee in enumerate(failid, 1):
    print(f"\r  {i}/{len(failid)}", end="", flush=True)
    v = {"tee": tee, **probe(tee)}
    osad = rel(tee).split(os.sep)
    v["kaust"] = osad[0] if len(osad) > 1 else "(juurkaust)"
    v["klass"] = klass(v)
    videod.append(v)
print("\n")

# Mida iga FullHD-st suurema videoga tehtaks
plaan, vahele, sihid = [], [], set()
for v in videod:
    if v["klass"] not in SUURED:
        continue
    baas, laiend = os.path.splitext(v["tee"])
    v["siht"] = v["tee"] if laiend.lower() == ".mp4" else baas + ".mp4"  # .mp4 asendatakse samas kohas
    if v["siht"] != v["tee"] and (os.path.exists(v["siht"]) or os.path.normcase(v["siht"]) in sihid):
        vahele.append(f"{rel(v['tee'])}  (sihtfail {os.path.basename(v['siht'])} on juba olemas)")
        continue
    sihid.add(os.path.normcase(v["siht"]))
    v["kadu"] = v["lisavood"]  # kodeeritakse ja kaotab seejuures lisavood
    plaan.append(v)
vigased = [rel(v["tee"]) for v in videod if v["klass"] == "viga"]

# Kaustakaupa tabel
tabel = defaultdict(lambda: defaultdict(float))
for v in videod:
    for rida in (tabel[v["kaust"]], tabel["KOKKU"]):
        rida["n"] += 1
        rida["kokku"] += v["suurus"]
        rida[v["klass"]] += v["suurus"]
        rida["h"] += v["kestus"] / 3600
        rida["kadu"] += v.get("kadu", False)

veerud = [k for k in KLASSID if tabel["KOKKU"][k] > 0]
kadu = tabel["KOKKU"]["kadu"] > 0
pais = (f"{'Kaust':<20}{'Faile':>6}{'Tunde':>7}{'Kokku GB':>10}" + "".join(f"{k:>9}" for k in veerud)
        + (f"{'Andmekadu':>11}" if kadu else ""))
print(pais)
print("-" * len(pais))
for nimi in sorted(k for k in tabel if k != "KOKKU") + ["KOKKU"]:
    if nimi == "KOKKU":
        print("-" * len(pais))
    r = tabel[nimi]
    print(f"{nimi[:19]:<20}{int(r['n']):>6}{r['h']:>7.1f}{r['kokku']/GB:>10.1f}"
          + "".join(f"{r[k]/GB:>9.1f}" for k in veerud) + (f"{int(r['kadu']):>11}" if kadu else ""))
if kadu:
    print("Andmekadu: mitmel kodeeritaval videol kaovad lisavood (nt GoPro GPS/telemeetria, ajakood, subtiitrid).")
print()

for pealkiri, read in [("Ei õnnestunud lugeda (veerg 'viga')", vigased),
                       ("Pooleli jäänud ajutised failid, võib kustutada", ajutised),
                       ("Vahele jäetakse", vahele)]:
    if read:
        print(f"{pealkiri} ({len(read)}):")
        for rida in read:
            print(f"  {rida}")
        print()

kokku = sum(f["suurus"] for f in plaan)
hinnang = sum(min(f["suurus"], f["kestus"] * HINNANG_MBPS * 1e6 / 8) for f in plaan)
print(f"Kodeeritakse 1080p-ks: {len(plaan)} faili, {kokku/GB:.1f} GB, {sum(f['kestus'] for f in plaan)/3600:.1f} h videot "
      f"(originaal asendatakse .mp4 failiga).")
print(f"Sääst umbes {(kokku - hinnang)/GB:.1f} GB (jäme hinnang, eeldab {HINNANG_MBPS} Mbit/s).")
if not plaan:
    sys.exit("\nPole midagi kodeerida.")
if input('\nOriginaalid kustutatakse pärast edukat kodeerimist. Alustamiseks kirjuta "jah": ').strip().lower() != "jah":
    sys.exit("Katkestatud, midagi ei muudetud.")

# 2) Kodeeri. Originaal asendatakse ainult siis, kui uus fail on kontrollitult korras ja väiksem.
saast, vead = 0, []
for f in plaan:
    vana, siht = f["tee"], f["siht"]
    ajutine = os.path.splitext(vana)[0] + ".tmp.mp4"
    heli = ["-c:a", "copy"] if f["aac"] else ["-c:a", "aac", "-b:a", "256k"]
    print(rel(vana), end="", flush=True)  # rida lõpetatakse, kui fail on valmis
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", vana,
                            "-map", "0:v:0", "-map", "0:a?", "-vf", VF, *VIDEO, *heli, "-map_metadata", "0",
                            "-movflags", "+faststart+use_metadata_tags", ajutine],
                           capture_output=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:  # ffmpeg'i esimene veateade on enamasti põhjus, järgmised on tagajärjed
            pohjus = next((rida.strip() for rida in r.stderr.splitlines() if rida.strip()), "")
            raise RuntimeError(f"ffmpeg kood {r.returncode}: {pohjus}")
        uus = probe(ajutine)
        if not uus["lyhem"] or abs(uus["kestus"] - f["kestus"]) > 1:
            raise RuntimeError("uue faili kestus ei klapi originaaliga")
        if uus["suurus"] >= f["suurus"]:
            raise RuntimeError("uus fail pole väiksem")
        kopeeri_ajad(vana, ajutine)
        if siht == vana:
            os.replace(ajutine, vana)  # üks samm: alati on alles kas vana või uus fail
        else:
            os.rename(ajutine, siht)   # enne uus paika, alles siis vana ära
            os.remove(vana)
        saast += f["suurus"] - uus["suurus"]
        print()
    except Exception as e:
        vead.append(f"{rel(vana)}: {e}")
        print(f" [FAIL] {e}")
    finally:
        if os.path.exists(ajutine):  # ka Ctrl+C korral
            os.remove(ajutine)

print(f"\nValmis: {len(plaan) - len(vead)}/{len(plaan)} faili kodeeritud, vabanes {saast/GB:.1f} GB.")
if vead:
    print(f"Ei õnnestunud ({len(vead)}), nende originaalid jäid alles:")
    for rida in vead:
        print(f"  {rida}")
