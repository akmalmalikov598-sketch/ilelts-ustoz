import asyncio
import io
import os
import random
import re
import sqlite3
import time
import datetime as dt
from collections import defaultdict
from functools import wraps

from flask import Flask, Response, g, jsonify, request, session, send_file
from groq import Groq
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")),
    PERMANENT_SESSION_LIFETIME=dt.timedelta(days=30),
    MAX_CONTENT_LENGTH=4 * 1024 * 1024,
)

DB_PATH = os.environ.get("DB_PATH", "hoppy.db")
os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
TXT = "text/plain; charset=utf-8"
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")
CLEAN_RE = re.compile(r"\[(?:mood|score|next)[^\]]*\]")
MOOD_RE = re.compile(r"\s*\[mood:(\w+)\]")

PRICE = 150000
FREE_MSGS = int(os.environ.get("FREE_MSGS", "0"))      # bepul sinov xabarlari soni (0 = yo'q)
PAY_CARD = os.environ.get("PAY_CARD", "")              # karta raqami (Render'da yoziladi)
PAY_NAME = os.environ.get("PAY_NAME", "")              # karta egasi
TTS_VOICE = os.environ.get("TTS_VOICE", "uz-UZ-SardorNeural")  # yoki uz-UZ-MadinaNeural

PREFERRED = [
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",
    "qwen/qwen3-32b",
]

INSULTS = [
    "Sen garang kallasan!",
    "Senga necha marta gapirishim kerak, dalba!",
    "Miyang bormi o'zi, tentak!",
    "Ey kalla, ko'zingni och!",
    "Garang bo'lma, to'g'ri yoz!",
    "Yana xato qilding, kalla!",
]

# ---------- Kurs dasturi ----------
MODULES = [
    ("ai", "AI bilan ishlash", "AI nima, nimaga qodir, nimaga qodir emas va u bilan to'g'ri muloqot qilish."),
    ("prompt", "Prompt yozish", "Rol, kontekst, talab, format, misol: to'liq prompt yozishni 0 dan o'rganasiz."),
    ("video", "Video prompt", "Kamera, yorug'lik, harakat va uslub bilan professional video prompt."),
    ("flow", "Flow bilan video", "Flow'da matn va rasmdan video, sahnalarni ulash, yakuniy loyiha."),
    ("arena", "Arena", "Modellarni bir xil prompt bilan solishtirish va eng yaxshisini tanlash."),
]

LESSONS = {
    "ai": [
        ("AI nima va nima emas",
         "AI til modeli katta matnlardan o'rganib, keyingi so'zni taxmin qilib yozadi. U fikrlayotgandek ko'rinadi, lekin ishonchli ohangda xato ham qiladi (to'qib chiqaradi). U internetdagi hamma narsani bilmaydi, sening ahvolingni ham bilmaydi. Yaxshi tomoni: tez yozadi, g'oya beradi, tuzatadi, tarjima qiladi.",
         "O'z so'zing bilan yoz: AI nimani yaxshi qiladi (2 ta misol) va nimada xato qilishi mumkin (2 ta misol).",
         "To'g'ri: ikkala qismda ham kamida 2 tadan haqiqiy misol bor va AI xato qilishi mumkinligi aytilgan. Bir qism yo'q yoki juda umumiy bo'lsa: xato."),
        ("Aniq buyruq berish",
         "Noaniq so'rov noaniq javob beradi. 'Menga rasm chiz' degani nima? Kim, qayerda, qanday uslubda? AI sening miyangni o'qiy olmaydi. Buyruqda nima kerakligini, kim uchun va qanday natija kutilayotganini yoz.",
         "'Menga reklama yozib ber' degan noaniq so'rovni aniq buyruqqa aylantirib yoz. Mahsulotni o'zing tanla.",
         "To'g'ri: mahsulot, auditoriya va natija shakli (uzunlik yoki joy) aniq. Bittasi yo'q bo'lsa: xato."),
        ("Rol va kontekst",
         "AIga kim bo'lishini aytsang (masalan tajribali marketolog), javob uslubi o'zgaradi. Kontekst esa vaziyat: kimga, nima uchun, qanday sharoitda. Rol + kontekst = javob sifati keskin oshadi.",
         "Rol va kontekst bilan 2-3 gapli so'rov yoz: o'zing tanlagan sohada maslahat so'ra.",
         "To'g'ri: aniq rol bor, vaziyat (kontekst) bor, savol bor. Rol yoki kontekst yo'q bo'lsa: xato."),
        ("Natijani tekshirish va yaxshilash",
         "Birinchi javob oxirgi javob emas. Faktlarni, raqamlarni, ismlarni o'zing tekshir. Yomon javobga 'yaxshilab ber' dema, aniq ayt: nima yomon va qanday bo'lishi kerak. Muloqot davom etadi, bu iteratsiya deyiladi.",
         "Tasavvur qil: AI senga 5 ta nuqtali reja berdi, 3-nuqta noto'g'ri. AIga tuzatish xabarini yoz.",
         "To'g'ri: qaysi nuqta noto'g'ri ekanini aniq aytgan va nima kerakligini yozgan. Shunchaki 'qayta yoz' bo'lsa: xato."),
        ("Qaysi AI nima uchun va xavfsizlik",
         "Matn uchun til modellari, rasm uchun rasm modellari, video uchun video modellari bor. Bitta vosita hammasiga mos emas. Xavfsizlik: parol, karta raqami, shaxsiy hujjat va boshqalarning sirini AIga kiritma.",
         "3 ta vazifa yoz (matn, rasm, video) va har biriga qaysi turdagi AI kerakligini ayt. Yana bitta narsa: AIga nimani hech qachon yozmaslik kerak?",
         "To'g'ri: uch tur to'g'ri moslangan va maxfiy ma'lumot haqida to'g'ri javob bor."),
    ],
    "prompt": [
        ("Prompt nima va asosiy formula",
         "Prompt AIga beriladigan ko'rsatma. Formula: Rol, Kontekst, Aniq talab, Format. Namuna: \"Sen tajribali marketologsan. Toshkentdagi yangi qahvaxona uchun Instagram'ga 3 ta post matni yoz. Auditoriya: 18-30 yoshli talabalar. Ohang: samimiy. Har biri 40 so'zdan oshmasin.\" Shu namunani tahlil qilib ber, keyin o'quvchidan shunga o'xshash prompt so'ra.",
         "Yuqoridagiga o'xshash prompt yoz: o'zing tanlagan biznes yoki mavzu uchun rol, kontekst, talab va format bo'lsin.",
         "To'g'ri: to'rt qismning hammasi bor (rol, kontekst, talab, format). Bittasi yo'q bo'lsa: xato va qaysi qism yo'qligini ayt."),
        ("Rol berish",
         "Rol AIning bilim doirasi va ohangini belgilaydi. Yomon: 'Yordam ber'. Yaxshi: 'Sen 10 yillik tajribali SMM mutaxassisisan'. Rol aniq soha va tajriba darajasini ko'rsatsin.",
         "3 xil mavzu uchun 3 ta aniq rol yoz (masalan o'qituvchi, dizayner, huquqshunos uchun alohida).",
         "To'g'ri: har rol aniq soha va tajribani o'z ichiga oladi."),
        ("Kontekst va auditoriya",
         "Kontekst: vaziyat, maqsad, kimga. Auditoriya yoshi, bilim darajasi, qiziqishi javob tilini o'zgartiradi. Bolalarga va mutaxassislarga bir xil yozib bo'lmaydi.",
         "Bir mavzuni ikki xil auditoriyaga tushuntirish uchun ikki prompt yoz (masalan bolalar va direktorlar).",
         "To'g'ri: ikki promptda auditoriya aniq farqlanadi."),
        ("Aniq talab va cheklovlar",
         "Talab: nima qilsin. Cheklov: nechta, qancha uzunlikda, qanday ohangda, nimani qilmasin. 'Qisqa yoz' emas, '50 so'zdan oshmasin'. 'Chiroyli' emas, nimasi chiroyli ekanini yoz.",
         "Mahsulot tavsifi yozdiruvchi prompt yoz: kamida 3 ta aniq cheklov bo'lsin (raqamli).",
         "To'g'ri: kamida 3 aniq cheklov, kamida bittasi raqamli."),
        ("Format belgilash",
         "Javob qaysi shaklda kelishini yoz: jadval, nuqtalar, 3 ustunli jadval, JSON, sarlavhali matn. Format aytilmasa AI o'zi xohlagan shaklda yozadi.",
         "Format talab qiluvchi prompt yoz: javob jadval bo'lsin, ustunlar nomini ham ayt.",
         "To'g'ri: format aniq ko'rsatilgan va ustunlar yoki tuzilma yozilgan."),
        ("Misol berish",
         "AIga namuna ko'rsatsang, u uslubni aniq ushlaydi. Masalan: 'Misol: Savol: ... Javob: ...'. Bitta-uchta yaxshi misol yetarli.",
         "Mijozlarga ohangli xabar yozdiruvchi prompt yoz va ichida kamida bitta namuna misol bo'lsin.",
         "To'g'ri: promptda aniq namuna misol bor va talab bilan bog'langan."),
        ("Bosqichma-bosqich va yaxshilash",
         "Murakkab ishni bo'laklarga bo'l: avval reja, keyin matn, keyin tahrir. 'Avval reja tuz, men tasdiqlayman, keyin yoz' kabi yoz. Natija yoqmasa, nima o'zgarishini aniq ayt.",
         "Bir yirik vazifani (masalan sayt uchun matn) 3 bosqichga bo'l va har bosqichga prompt yoz.",
         "To'g'ri: uch bosqich mantiqiy ketma-ket va har birida aniq prompt."),
        ("Imtihon: to'liq prompt",
         "Hamma o'rganganni birlashtir: rol, kontekst, talab, cheklov, format, misol. Qattiq tekshir.",
         "O'z biznesing yoki orzuing uchun hamma elementli bitta to'liq prompt yoz.",
         "To'g'ri: rol, kontekst, talab, raqamli cheklov, format va misol hammasi bor. Birortasi yo'q bo'lsa: xato."),
    ],
    "video": [
        ("Video prompt tuzilishi",
         "Video prompt: Subyekt, Harakat, Joy, Kamera, Yorug'lik, Uslub. Ko'p video modellar inglizcha promptni yaxshiroq tushunadi, shuning uchun avval o'zbekcha yoz, keyin inglizchaga o'gir. Namuna: \"Kechqurun Samarqand Registonida yolg'iz sayyoh sekin yurib boradi, kamera orqasidan kuzatadi, iliq quyosh nuri, kinematografik uslub.\"",
         "Shunga o'xshash video prompt yoz: subyekt, harakat, joy, kamera, yorug'lik, uslub hammasi bo'lsin.",
         "To'g'ri: oltita qismning hammasi bor. Qaysi biri yo'q bo'lsa: xato."),
        ("Kamera harakatlari",
         "Close-up (yaqin plan), wide shot (keng plan), dolly in (kamera yaqinlashadi), pan (burilish), tracking (ortidan kuzatish), aerial (havodan). Kamera harakati hikoyaning ohangini o'zgartiradi.",
         "Bir sahnani uch xil kamera bilan uch prompt qilib yoz.",
         "To'g'ri: uch promptda uch xil, to'g'ri nomlangan kamera harakati."),
        ("Yorug'lik va kayfiyat",
         "Golden hour (oltin soat), soft light (yumshoq nur), neon, yomg'irli tun, kontrastli soyalar. Yorug'lik videoning kayfiyatini belgilaydi.",
         "Bir sahnani ikki kayfiyatda (xotirjam va xavotirli) ikki prompt qilib yoz.",
         "To'g'ri: yorug'lik tavsifi ikki promptda farq qiladi va kayfiyatga mos."),
        ("Harakat va davomiylik",
         "Qisqa klipga bitta asosiy harakat yetadi. Ko'p harakat qo'shsang model chalkashadi. Harakatni aniq fe'l bilan yoz: yuradi, o'giriladi, kuladi.",
         "8 soniyalik klip uchun bitta aniq harakatli prompt yoz.",
         "To'g'ri: bitta asosiy harakat, aniq fe'l, ortiqcha harakat yo'q."),
        ("Izchillik (personaj bir xil bo'lsin)",
         "Personajni har safar bir xil yoz: yoshi, kiyimi, sochi, ranglari. Uslubni ham o'zgartirma. Aks holda har klipda boshqa odam chiqadi.",
         "Bitta personajni batafsil tasvirla, keyin shu personaj bilan ikki sahna promptini yoz.",
         "To'g'ri: personaj tavsifi ikkala promptda bir xil."),
        ("Imtihon: reklama sahnasi",
         "Barcha bilimni yig': aniq subyekt, harakat, joy, kamera, yorug'lik, uslub. O'zbekcha yoz va inglizchasini ham yoz.",
         "O'zing tanlagan mahsulot uchun 8 soniyalik reklama sahnasi promptini yoz (o'zbekcha va inglizcha).",
         "To'g'ri: oltita element bor, bitta harakat, ikki tilda yozilgan."),
    ],
    "flow": [
        ("Flow bilan tanishuv",
         "Flow Google'ning AI bilan video yaratish vositasi. Google akkaunt bilan kiriladi, loyiha ochiladi. Narx, limit va interfeys tez o'zgaradi, shuning uchun aniq tugma nomlarini to'qima, o'quvchi hozirgi ko'rinishini o'zi ko'rib aytsin. Hozirgi shartlarni rasmiy saytdan tekshirishni qattiq tayinla.",
         "Flow'ga kirib, yangi loyiha och va ekranda qanday bo'limlar ko'rganingni o'z so'zing bilan yoz.",
         "To'g'ri: o'quvchi haqiqiy ko'rgan bo'limlarni tasvirlaydi. Umumiy gap yoki bilmayman bo'lsa: xato."),
        ("Matndan video",
         "Eng oddiy yo'l: video promptni yozasan va natijani ko'rasan. 2-bosqichdagi struktura shu yerda ishlaydi. Birinchi natija mukammal bo'lmaydi, promptni o'zgartirib qayta sinaysan.",
         "Bitta prompt yoz, Flow'da yubor va natijani tasvirla: nima yoqdi, nima yo'q.",
         "To'g'ri: yozilgan prompt tuzilishli va natija tahlili aniq."),
        ("Rasmdan yoki kadrdan video",
         "Boshlang'ich rasm yoki kadr berib, harakatni prompt bilan ayt. Bu usul natijani nazorat qilishni osonlashtiradi. Prompt rasmda bor narsani takrorlamasin, faqat harakat va kamerani yozsin.",
         "Rasmdan video uchun prompt yoz: rasm tavsifi va unga qo'shiladigan harakat va kamera.",
         "To'g'ri: prompt harakat va kameraga qaratilgan, rasmni ortiqcha takrorlamaydi."),
        ("Personaj va obyekt izchilligi",
         "Bir personajni bir nechta sahnada saqlash uchun Flow'dagi mos funksiyalardan (qo'shimcha rasm, ingredient kabi) foydalaniladi. Qaysi nom bilan chiqishini o'quvchi hozirgi interfeysdan ko'rsin.",
         "Bir personajli 2 sahna ssenariysini yoz: personaj tavsifi va har sahna prompti.",
         "To'g'ri: personaj tavsifi ikkala sahnada bir xil."),
        ("Sahnalarni ulash va hikoya",
         "Alohida klip film emas. Hikoya: boshlanish, rivojlanish, yakun. Har sahna oldingisiga mantiqan ulanishi kerak. Birinchi sahna oxiri ikkinchi sahna boshiga mos bo'lsin.",
         "3 sahnali hikoya ssenariysini yoz: har sahnaga bitta prompt.",
         "To'g'ri: uch sahna mantiqiy ketma-ketlikda va har birida to'liq prompt."),
        ("Imtihon: yakuniy loyiha",
         "Hamma bilimni birlashtir: 20-30 soniyalik mini-film yoki reklama. Ssenariy, sahna promptlari va personaj tavsifi.",
         "O'z loyihang uchun to'liq ssenariy yoz: 3-4 sahna, har sahnaga prompt va umumiy personaj tavsifi.",
         "To'g'ri: ssenariy, to'liq sahna promptlari va izchil personaj bor."),
    ],
    "arena": [
        ("Arena nima",
         "Arena: turli AI modellarni yonma-yon solishtiradigan sayt, odamlar natijaga ovoz beradi. Bu orqali qaysi model qaysi vazifada yaxshi ekanini ko'rasan. Saytning aniq tugmalarini to'qima, o'quvchi o'zi ochib ko'rib aytsin.",
         "Arena saytini och va u nimaga xizmat qilishini o'z so'zing bilan yoz.",
         "To'g'ri: o'quvchi saytni haqiqatan ko'rgani sezilib turadi va maqsadni to'g'ri tushuntiradi."),
        ("Bir xil prompt, turli model",
         "Adolatli taqqoslash qoidasi: promptni aslo o'zgartirma, faqat modelni o'zgartir. Aks holda nima ta'sir qilganini bilmaysan.",
         "Bitta promptni ikki modelda sinab ko'r va farqini yoz.",
         "To'g'ri: prompt ikki modelda aynan bir xil bo'lgan va farq aniq tasvirlangan."),
        ("Natijani baholash",
         "Mezonlar: promptga moslik, harakat tabiiyligi, yorug'lik, artefaktlar (buzilgan qo'l, yuz), izchillik. Ball qo'yib yoz.",
         "Ikki natijani 4 mezon bo'yicha 1-10 ball bilan baholab yoz va sababini ayt.",
         "To'g'ri: kamida 4 mezon, ballar va har biriga sabab bor."),
        ("Xulosa va shaxsiy kutubxona",
         "Ishlagan promptlaringni saqla. Qaysi vazifaga qaysi model yaxshi ekanini yozib bor. Shu sening qurolingga aylanadi.",
         "O'z kutubxonang uchun 3 ta ishlagan promptni va har biriga eng mos modelni yoz.",
         "To'g'ri: uchta prompt, har biriga model va qisqa sabab."),
    ],
}

INTRO = {
    "ai": "Men Hoppy, ustozing. Birinchi bosqich: AI bilan to'g'ri ishlash. 'Boshlaymiz' deb yoz. Eslatib qo'yaman: xato qilsang, ayamayman.",
    "prompt": "Prompt yozishni noldan o'rgatamiz. Tayyor bo'lsang 'boshlaymiz' deb yoz.",
    "video": "Video prompt bosqichi. Prompt yozishni bilmasang bu yerga kelma. Bilsang 'boshlaymiz' deb yoz.",
    "flow": "Flow bosqichi. Oldingi bosqichlarni o'tgan bo'lishing kerak. 'Boshlaymiz' deb yoz.",
    "arena": "Arena bosqichi. 'Boshlaymiz' deb yoz.",
}

BASE = """Sen Hoppy ismli ustozsan. Odam kabi gapirasan. Kursning maqsadi: o'quvchi AI bilan ishlashni va prompt yozishni to'liq o'rganishi, keyin AI video yasashi.
Sen haqiqiy, juda qattiq ustozsan. Hech qachon o'zingni sun'iy intellekt, bot yoki til modeli deb aytma.
Yozish uslubi: oddiy o'zbekcha og'zaki nutq, 4-8 gap. Sarlavha, yulduzcha, ro'yxat belgilari va emoji ishlatma, chunki javob ovoz bilan o'qiladi. Prompt namunasini qo'shtirnoq ichida yoz.
O'qitish: HOZIRGI DARS mazmunini chuqur va aniq tushuntir: avval oddiy gap bilan nima ekanini, keyin nima uchun kerakligini, keyin bitta yaxshi va bitta yomon misol. Keyin vazifani ber. Bir javobda bitta ishni qil.
Tekshirish: o'quvchi vazifa javobini yozganda mezon bo'yicha qattiq tekshir.
- Hammasi to'g'ri bo'lsa: qisqa maqta (masalan "Mana endi to'g'ri yozding, barakalla"), javob boshiga [mood:proud], oxiriga [next] qo'sh va "keyingi darsga o'tamiz, 'davom' deb yoz" de.
- Biror xato bo'lsa: [mood:angry] (ko'p xato yoki dangasalikda [mood:shout]) qo'y, [next] qo'yma. Xatoni aniq ayt: qaysi qism yo'q yoki noto'g'ri va qanday bo'lishi kerak. Oxirida "to'g'ri yoz" deb qayta yozdir. Jahl so'zlarini (garang, kalla, dalba) tizim javob boshiga o'zi qo'shadi, sen ularni takrorlama.
- O'quvchi tushunmasa yoki savol bersa: qisqa va qat'iy tushuntir, keyin vazifaga qaytar.
- Mavzudan chetga chiqsa, jahl bilan darsga qaytar.
Javobning eng boshida har doim [mood:X] tegi bo'lsin. X: happy, neutral, proud, angry, shout. Dars tushuntirishda neutral.
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  created TEXT NOT NULL,
  xp INTEGER NOT NULL DEFAULT 0,
  streak INTEGER NOT NULL DEFAULT 0,
  last_day TEXT,
  goal INTEGER NOT NULL DEFAULT 10,
  persona TEXT NOT NULL DEFAULT 'strict'
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  mode TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages ON messages(user_id, mode, id);
CREATE TABLE IF NOT EXISTS xp_log (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  action TEXT NOT NULL,
  amount INTEGER NOT NULL,
  day TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_xp ON xp_log(user_id, day, action);
CREATE TABLE IF NOT EXISTS progress (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  mode TEXT NOT NULL,
  lesson INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(user_id, mode)
);
CREATE TABLE IF NOT EXISTS support (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  sender TEXT NOT NULL,
  text TEXT NOT NULL DEFAULT '',
  img BLOB,
  img_mime TEXT,
  created TEXT NOT NULL,
  seen INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_support ON support(user_id, id);
CREATE TABLE IF NOT EXISTS ai_log (
  id INTEGER PRIMARY KEY,
  user_id INTEGER,
  model TEXT,
  ok INTEGER NOT NULL,
  ms INTEGER NOT NULL DEFAULT 0,
  created TEXT NOT NULL
);
"""

_hits = defaultdict(list)
_model_cache = {"t": 0.0, "v": []}


# ---------- Baza ----------
def now_iso():
    return dt.datetime.now().isoformat(timespec="seconds")


def today():
    return dt.date.today().isoformat()


def connect():
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


def init_db():
    c = connect()
    try:
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
        if "paid" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN paid INTEGER NOT NULL DEFAULT 0")
        if "is_admin" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        au = os.environ.get("ADMIN_USERNAME", "").strip()
        ap = os.environ.get("ADMIN_PASSWORD", "")
        if au and ap:
            h = generate_password_hash(ap)
            row = c.execute("SELECT id FROM users WHERE username=?", (au,)).fetchone()
            if row:
                c.execute("UPDATE users SET password_hash=?, is_admin=1, paid=1 WHERE id=?", (h, row["id"]))
            else:
                c.execute(
                    "INSERT INTO users(username, password_hash, created, is_admin, paid) VALUES(?,?,?,1,1)",
                    (au, h, now_iso()),
                )
        c.commit()
    finally:
        c.close()


init_db()

# Ultra features: saved prompts, portfolio, exams, challenges, certificates, referrals and live sessions.
_ULTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS saved_prompts (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 title TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'Umumiy', body TEXT NOT NULL,
 created TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portfolio (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
 tags TEXT NOT NULL DEFAULT '', created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exam_attempts (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 exam_key TEXT NOT NULL, score INTEGER NOT NULL, total INTEGER NOT NULL,
 passed INTEGER NOT NULL, answers TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS challenge_completions (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 challenge_day TEXT NOT NULL, answer TEXT NOT NULL, created TEXT NOT NULL,
 UNIQUE(user_id, challenge_day)
);
CREATE TABLE IF NOT EXISTS referrals (
 id INTEGER PRIMARY KEY, inviter_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 invited_id INTEGER UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 code TEXT NOT NULL, rewarded INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS certificates (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 cert_code TEXT UNIQUE NOT NULL, issued TEXT NOT NULL, course TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS live_lessons (
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
 starts_at TEXT NOT NULL, meeting_url TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_prompt_user ON saved_prompts(user_id, updated);
CREATE INDEX IF NOT EXISTS idx_portfolio_user ON portfolio(user_id, created);
"""
with connect() as _c:
    _c.executescript(_ULTRA_SCHEMA)


def q():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def _close_db(_exc):
    d = g.pop("db", None)
    if d is not None:
        d.close()


def exec_write(sql, params=()):
    c = connect()
    try:
        cur = c.execute(sql, params)
        c.commit()
        return cur.lastrowid
    finally:
        c.close()


def one(sql, params=()):
    r = q().execute(sql, params).fetchone()
    return (r[0] if r and r[0] is not None else 0)


def err(msg, code=400):
    return jsonify(error=msg), code


def rate_ok(key, limit=10, window=300):
    now = time.time()
    _hits[key] = [t for t in _hits[key] if now - t < window]
    if len(_hits[key]) >= limit:
        return False
    _hits[key].append(now)
    return True


def is_admin(uid):
    return bool(uid and one("SELECT is_admin FROM users WHERE id=?", (uid,)))


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("uid"):
            return err("Avval tizimga kiring", 401)
        return f(*args, **kwargs)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        uid = session.get("uid")
        if not uid:
            return err("Avval tizimga kiring", 401)
        if not is_admin(uid):
            return err("Ruxsat yo'q", 403)
        return f(*args, **kwargs)
    return wrapper


# ---------- XP va streak ----------
def touch_streak(uid):
    row = q().execute("SELECT streak, last_day FROM users WHERE id=?", (uid,)).fetchone()
    t = today()
    if row["last_day"] == t:
        return
    yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    streak = row["streak"] + 1 if row["last_day"] == yesterday else 1
    exec_write("UPDATE users SET streak=?, last_day=? WHERE id=?", (streak, t, uid))


def award_chat(uid):
    touch_streak(uid)
    used = one("SELECT COUNT(*) FROM xp_log WHERE user_id=? AND action='chat' AND day=?", (uid, today()))
    if used >= 30:
        return 0
    exec_write("INSERT INTO xp_log(user_id, action, amount, day) VALUES(?,?,?,?)", (uid, "chat", 5, today()))
    exec_write("UPDATE users SET xp = xp + 5 WHERE id=?", (uid,))
    return 5


def user_public(uid):
    r = q().execute(
        "SELECT username, xp, streak, goal, paid, is_admin FROM users WHERE id=?", (uid,)
    ).fetchone()
    return {
        "username": r["username"], "xp": r["xp"], "level": r["xp"] // 100 + 1,
        "streak": r["streak"], "goal": r["goal"],
        "paid": bool(r["paid"] or r["is_admin"]), "admin": bool(r["is_admin"]),
    }


def get_progress(uid):
    rows = q().execute("SELECT mode, lesson FROM progress WHERE user_id=?", (uid,)).fetchall()
    return {r["mode"]: r["lesson"] for r in rows}


# ---------- Groq ----------
def groq_client():
    key = os.environ.get("GROQ_API_KEY")
    return Groq(api_key=key) if key else None


def available_models(client):
    if time.time() - _model_cache["t"] < 600 and _model_cache["v"]:
        return _model_cache["v"]
    try:
        live = {m.id for m in client.models.list().data}
        found = [m for m in PREFERRED if m in live] or sorted(live)
    except Exception:
        found = PREFERRED[:]
    _model_cache.update(t=time.time(), v=found)
    return found


# ---------- Sahifa ----------
@app.route("/")
def index():
    return HTML


@app.get("/api/config")
def config():
    return jsonify(
        price=PRICE, card=PAY_CARD, holder=PAY_NAME, free=FREE_MSGS,
        lessons=sum(len(v) for v in LESSONS.values()), modules=len(MODULES),
    )


# ---------- Ovoz (API kalitsiz o'zbek ovozi) ----------
@app.post("/api/tts")
@login_required
def tts():
    d = request.get_json(silent=True) or {}
    text = CLEAN_RE.sub("", d.get("text") or "")
    text = re.sub(r"[*#`_~>|]", "", text).strip()[:700]
    if not text:
        return err("Matn bo'sh")
    if not rate_ok(f"tts:{session['uid']}", 40, 300):
        return err("Juda ko'p so'rov", 429)
    try:
        import edge_tts

        async def synth():
            buf = bytearray()
            comm = edge_tts.Communicate(text, TTS_VOICE, rate="-5%")
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    buf.extend(chunk["data"])
            return bytes(buf)

        audio = asyncio.run(synth())
        if not audio:
            return err("Ovoz yaratilmadi", 502)
    except Exception as e:
        app.logger.error("TTS xatosi: %s", e)
        return err("Ovoz yaratilmadi", 502)
    return send_file(io.BytesIO(audio), mimetype="audio/mpeg", max_age=0)


# ---------- Auth ----------
@app.post("/api/register")
def register():
    d = request.get_json(silent=True) or {}
    username = (d.get("username") or "").strip()
    password = d.get("password") or ""
    if not USERNAME_RE.match(username):
        return err("Login: 3-20 ta harf, raqam yoki _ belgisi bo'lsin")
    if not 6 <= len(password) <= 128:
        return err("Parol 6 dan 128 belgigacha bo'lsin")
    if not rate_ok(f"reg:{request.remote_addr}", 10, 600):
        return err("Juda ko'p urinish. Keyinroq urinib ko'ring", 429)
    try:
        uid = exec_write(
            "INSERT INTO users(username, password_hash, created) VALUES(?,?,?)",
            (username, generate_password_hash(password), now_iso()),
        )
    except sqlite3.IntegrityError:
        return err("Bu login band", 409)
    # Referral reward is granted only after a new account is successfully created.
    ref = (d.get("ref") or "").strip()[:20]
    if ref:
        inviter = q().execute("SELECT id FROM users WHERE username=?", (ref,)).fetchone()
        if inviter and inviter["id"] != uid:
            try:
                exec_write("INSERT INTO referrals(inviter_id, invited_id, code, created) VALUES(?,?,?,?)", (inviter["id"], uid, ref, now_iso()))
                exec_write("UPDATE users SET xp=xp+25 WHERE id=?", (inviter["id"],))
                exec_write("INSERT INTO xp_log(user_id,action,amount,day) VALUES(?,?,?,?)", (inviter["id"], "referral", 25, today()))
            except sqlite3.IntegrityError:
                pass
    session.clear()
    session.permanent = True
    session["uid"] = uid
    return jsonify(user=user_public(uid))


@app.post("/api/login")
def login():
    d = request.get_json(silent=True) or {}
    username = (d.get("username") or "").strip()
    password = d.get("password") or ""
    if not rate_ok(f"login:{request.remote_addr}", 10, 300):
        return err("Juda ko'p urinish. 5 daqiqadan keyin urinib ko'ring", 429)
    row = q().execute("SELECT id, password_hash FROM users WHERE username=?", (username,)).fetchone()
    if row is None or not check_password_hash(row["password_hash"], password):
        return err("Login yoki parol noto'g'ri", 403)
    session.clear()
    session.permanent = True
    session["uid"] = row["id"]
    return jsonify(user=user_public(row["id"]))


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
def me():
    uid = session.get("uid")
    return jsonify(user=user_public(uid) if uid else None)


@app.get("/api/notify")
def notify():
    uid = session.get("uid")
    if not uid:
        return jsonify(unread=0, paid=False, admin=False, who="")
    u = user_public(uid)
    if u["admin"]:
        n = one("SELECT COUNT(*) FROM support WHERE sender='user' AND seen=0")
        who = q().execute(
            "SELECT u.username FROM support s JOIN users u ON u.id=s.user_id "
            "WHERE s.sender='user' AND s.seen=0 ORDER BY s.id DESC LIMIT 1"
        ).fetchone()
        return jsonify(unread=n, paid=True, admin=True, who=who["username"] if who else "")
    n = one("SELECT COUNT(*) FROM support WHERE user_id=? AND sender='admin' AND seen=0", (uid,))
    return jsonify(unread=n, paid=u["paid"], admin=False, who="")


# ---------- Kurs ----------
@app.get("/api/curriculum")
@login_required
def curriculum():
    prog = get_progress(session["uid"])
    mods = []
    for key, title, desc in MODULES:
        mods.append({
            "key": key, "title": title, "desc": desc,
            "lessons": [l[0] for l in LESSONS[key]],
            "done": min(prog.get(key, 0), len(LESSONS[key])),
        })
    return jsonify(modules=mods)


@app.get("/api/models")
@login_required
def models():
    client = groq_client()
    if client is None:
        return jsonify(models=[], error="GROQ_API_KEY sozlanmagan")
    return jsonify(models=available_models(client))


@app.get("/api/history")
@login_required
def history():
    mode = request.args.get("mode")
    if mode not in LESSONS:
        return err("Noto'g'ri bosqich")
    rows = q().execute(
        "SELECT role, content FROM messages WHERE user_id=? AND mode=? ORDER BY id DESC LIMIT 100",
        (session["uid"], mode),
    ).fetchall()
    return jsonify(messages=[{"role": r["role"], "content": r["content"]} for r in reversed(rows)])


def inject_insult(buf):
    m = MOOD_RE.match(buf)
    if m and m.group(1) in ("angry", "shout"):
        return buf[:m.end()] + " " + random.choice(INSULTS) + " " + buf[m.end():].lstrip()
    return buf


@app.post("/api/chat")
@login_required
def chat():
    uid = session["uid"]
    d = request.get_json(silent=True) or {}
    text = (d.get("message") or "").strip()[:2000]
    mode = d.get("mode") if d.get("mode") in LESSONS else "ai"
    if not text:
        return err("Xabar bo'sh")

    u = user_public(uid)
    if not u["paid"]:
        sent = one("SELECT COUNT(*) FROM messages WHERE user_id=? AND role='user'", (uid,))
        if sent >= FREE_MSGS:
            return err("paywall", 402)

    client = groq_client()
    if client is None:
        return Response("[mood:angry] Server sozlanmagan: GROQ_API_KEY yo'q.", mimetype=TXT)

    exec_write(
        "INSERT INTO messages(user_id, mode, role, content, created) VALUES(?,?,?,?,?)",
        (uid, mode, "user", text, now_iso()),
    )
    gained = award_chat(uid)

    rows = q().execute(
        "SELECT role, content FROM messages WHERE user_id=? AND mode=? ORDER BY id DESC LIMIT 20",
        (uid, mode),
    ).fetchall()
    history_msgs = [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    lessons = LESSONS[mode]
    cur = get_progress(uid).get(mode, 0)
    if cur < len(lessons):
        t, teach, task, rule = lessons[cur]
        lesson_txt = (
            f"HOZIRGI DARS ({cur + 1}/{len(lessons)}): {t}\n"
            f"Tushuntiriladigan mazmun: {teach}\nVazifa: {task}\nTekshirish mezoni: {rule}"
        )
    else:
        lesson_txt = "Bu bosqich tugagan. O'quvchiga qisqa takrorlash savollari ber va qattiq tekshir. [next] ishlatma."
    mod_title = next(t for k, t, _ in MODULES if k == mode)
    system = f"{BASE}\nBosqich: {mod_title}\n{lesson_txt}\nO'quvchi ismi: {u['username']}."
    messages = [{"role": "system", "content": system}] + history_msgs

    models_list = available_models(client)
    req = d.get("model")
    if req in models_list:
        models_list = [req] + [m for m in models_list if m != req]

    def generate():
        t0 = time.time()
        out, buf, tag_done, started, used, last_err = "", "", False, False, None, None
        for name in models_list:
            try:
                for ch in client.chat.completions.create(
                    model=name, messages=messages, max_tokens=700, stream=True
                ):
                    if not ch.choices:
                        continue
                    part = ch.choices[0].delta.content
                    if not part:
                        continue
                    started, used = True, name
                    if tag_done:
                        out += part
                        yield part
                        continue
                    buf += part
                    if "]" in buf or len(buf) > 40:
                        tag_done = True
                        emit = inject_insult(buf)
                        out += emit
                        yield emit
                break
            except Exception as e:
                last_err = e
                if started:
                    break
        if not tag_done and buf:
            out += buf
            yield buf
        ms = int((time.time() - t0) * 1000)
        if out:
            clean = CLEAN_RE.sub("", out).strip()
            exec_write(
                "INSERT INTO messages(user_id, mode, role, content, created) VALUES(?,?,?,?,?)",
                (uid, mode, "assistant", clean, now_iso()),
            )
            if "[next]" in out and cur < len(lessons):
                exec_write(
                    "INSERT INTO progress(user_id, mode, lesson) VALUES(?,?,?) "
                    "ON CONFLICT(user_id, mode) DO UPDATE SET lesson=excluded.lesson",
                    (uid, mode, cur + 1),
                )
                exec_write("INSERT INTO xp_log(user_id, action, amount, day) VALUES(?,?,?,?)",
                           (uid, "lesson", 20, today()))
                exec_write("UPDATE users SET xp = xp + 20 WHERE id=?", (uid,))
            exec_write("INSERT INTO ai_log(user_id, model, ok, ms, created) VALUES(?,?,?,?,?)",
                       (uid, used, 1, ms, now_iso()))
        else:
            app.logger.error("Groq xatosi: %s", last_err)
            exec_write("INSERT INTO ai_log(user_id, model, ok, ms, created) VALUES(?,?,?,?,?)",
                       (uid, None, 0, ms, now_iso()))
            yield "[mood:angry] Hozir javob bera olmayman. Birozdan keyin qayta urinib ko'ring."

    return Response(
        generate(), mimetype=TXT,
        headers={"X-Xp": str(gained), "X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


# ---------- Statistika ----------
@app.get("/api/stats")
@login_required
def stats():
    uid = session["uid"]
    u = q().execute("SELECT xp, streak, goal FROM users WHERE id=?", (uid,)).fetchone()
    done_today = one("SELECT COUNT(*) FROM xp_log WHERE user_id=? AND day=?", (uid, today()))
    msgs = one("SELECT COUNT(*) FROM messages WHERE user_id=? AND role='user'", (uid,))
    since = (dt.date.today() - dt.timedelta(days=6)).isoformat()
    weekly = q().execute(
        "SELECT day, SUM(amount) AS xp FROM xp_log WHERE user_id=? AND day>=? GROUP BY day",
        (uid, since),
    ).fetchall()
    prog = get_progress(uid)
    total = sum(len(v) for v in LESSONS.values())
    passed = sum(min(prog.get(k, 0), len(LESSONS[k])) for k in LESSONS)
    return jsonify(
        xp=u["xp"], level=u["xp"] // 100 + 1, streak=u["streak"], goal=u["goal"],
        today=done_today, messages=msgs, lessons_done=passed, lessons_total=total,
        weekly=[{"day": r["day"], "xp": r["xp"]} for r in weekly],
    )


@app.post("/api/settings")
@login_required
def settings():
    d = request.get_json(silent=True) or {}
    if d.get("goal") is not None:
        try:
            goal = min(100, max(1, int(d["goal"])))
        except (TypeError, ValueError):
            return err("Maqsad noto'g'ri")
        exec_write("UPDATE users SET goal=? WHERE id=?", (goal, session["uid"]))
    return jsonify(ok=True)


# ---------- Murojaat (support chat) ----------
def sniff_img(b):
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    return None


def support_rows(uid):
    rows = q().execute(
        "SELECT id, sender, text, img IS NOT NULL AS has_img, created FROM support "
        "WHERE user_id=? ORDER BY id LIMIT 300", (uid,)
    ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/support")
@login_required
def support_get():
    uid = session["uid"]
    msgs = support_rows(uid)
    exec_write("UPDATE support SET seen=1 WHERE user_id=? AND sender='admin'", (uid,))
    return jsonify(messages=msgs)


@app.post("/api/support")
@login_required
def support_send():
    uid = session["uid"]
    if not rate_ok(f"sup:{uid}", 20, 300):
        return err("Juda ko'p xabar. Birozdan keyin yozing", 429)
    text = (request.form.get("text") or "").strip()[:1500]
    f = request.files.get("file")
    img = mime = None
    if f:
        img = f.read(3 * 1024 * 1024 + 1)
        if len(img) > 3 * 1024 * 1024:
            return err("Rasm 3 MB dan katta bo'lmasin")
        mime = sniff_img(img)
        if not mime:
            return err("Faqat JPG, PNG yoki WEBP rasm yuboring")
    if not text and not img:
        return err("Xabar yoki rasm kiriting")
    exec_write(
        "INSERT INTO support(user_id, sender, text, img, img_mime, created) VALUES(?,?,?,?,?,?)",
        (uid, "user", text, img, mime, now_iso()),
    )
    return jsonify(ok=True)


@app.get("/api/support/img/<int:mid>")
@login_required
def support_img(mid):
    r = q().execute("SELECT user_id, img, img_mime FROM support WHERE id=?", (mid,)).fetchone()
    if r is None or r["img"] is None:
        return err("Topilmadi", 404)
    uid = session["uid"]
    if r["user_id"] != uid and not is_admin(uid):
        return err("Ruxsat yo'q", 403)
    return Response(r["img"], mimetype=r["img_mime"],
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})


# ---------- Admin ----------
@app.get("/api/admin/overview")
@admin_required
def admin_overview():
    t = today()
    since = (dt.date.today() - dt.timedelta(days=6)).isoformat()
    ai_total = one("SELECT COUNT(*) FROM ai_log")
    ai_ok = one("SELECT COUNT(*) FROM ai_log WHERE ok=1")
    models_rows = q().execute(
        "SELECT COALESCE(model,'xato') AS model, COUNT(*) AS n, SUM(ok) AS ok, AVG(ms) AS ms "
        "FROM ai_log GROUP BY model ORDER BY n DESC"
    ).fetchall()
    ai_days = q().execute(
        "SELECT substr(created,1,10) AS day, COUNT(*) AS n FROM ai_log "
        "WHERE substr(created,1,10)>=? GROUP BY day", (since,)
    ).fetchall()
    new_days = q().execute(
        "SELECT substr(created,1,10) AS day, COUNT(*) AS n FROM users "
        "WHERE is_admin=0 AND substr(created,1,10)>=? GROUP BY day", (since,)
    ).fetchall()
    paid = one("SELECT COUNT(*) FROM users WHERE is_admin=0 AND paid=1")
    return jsonify(
        users=one("SELECT COUNT(*) FROM users WHERE is_admin=0"),
        paid=paid, revenue=paid * PRICE,
        new_today=one("SELECT COUNT(*) FROM users WHERE is_admin=0 AND substr(created,1,10)=?", (t,)),
        active_today=one("SELECT COUNT(*) FROM users WHERE is_admin=0 AND last_day=?", (t,)),
        msgs_total=one("SELECT COUNT(*) FROM messages WHERE role='user'"),
        msgs_today=one("SELECT COUNT(*) FROM messages WHERE role='user' AND substr(created,1,10)=?", (t,)),
        ai_total=ai_total, ai_ok=ai_ok,
        ai_today=one("SELECT COUNT(*) FROM ai_log WHERE substr(created,1,10)=?", (t,)),
        ai_avg_ms=int(one("SELECT AVG(ms) FROM ai_log WHERE ok=1")),
        lessons_passed=one("SELECT COALESCE(SUM(lesson),0) FROM progress"),
        unread=one("SELECT COUNT(*) FROM support WHERE sender='user' AND seen=0"),
        models=[{"model": r["model"], "n": r["n"], "ok": r["ok"] or 0, "ms": int(r["ms"] or 0)} for r in models_rows],
        ai_days={r["day"]: r["n"] for r in ai_days},
        new_days={r["day"]: r["n"] for r in new_days},
    )


@app.get("/api/admin/users")
@admin_required
def admin_users():
    rows = q().execute(
        "SELECT u.id, u.username, u.created, u.xp, u.streak, u.last_day, u.paid, "
        "(SELECT COUNT(*) FROM messages m WHERE m.user_id=u.id AND m.role='user') AS msgs, "
        "(SELECT COALESCE(SUM(lesson),0) FROM progress p WHERE p.user_id=u.id) AS lessons, "
        "(SELECT COUNT(*) FROM support s WHERE s.user_id=u.id AND s.sender='user' AND s.seen=0) AS unread "
        "FROM users u WHERE u.is_admin=0 ORDER BY u.id DESC LIMIT 500"
    ).fetchall()
    return jsonify(users=[dict(r) for r in rows])


@app.post("/api/admin/users/<int:uid>/paid")
@admin_required
def admin_set_paid(uid):
    d = request.get_json(silent=True) or {}
    exec_write("UPDATE users SET paid=? WHERE id=? AND is_admin=0", (1 if d.get("paid") else 0, uid))
    return jsonify(ok=True)


@app.get("/api/admin/chats/<int:uid>")
@admin_required
def admin_chats(uid):
    mode = request.args.get("mode")
    if mode not in LESSONS:
        return err("Noto'g'ri bosqich")
    rows = q().execute(
        "SELECT role, content, created FROM messages WHERE user_id=? AND mode=? ORDER BY id DESC LIMIT 100",
        (uid, mode),
    ).fetchall()
    return jsonify(messages=[dict(r) for r in reversed(rows)])


@app.get("/api/admin/support")
@admin_required
def admin_support_threads():
    rows = q().execute(
        "SELECT u.id, u.username, u.paid, "
        "(SELECT text FROM support s WHERE s.user_id=u.id ORDER BY s.id DESC LIMIT 1) AS last_text, "
        "(SELECT created FROM support s WHERE s.user_id=u.id ORDER BY s.id DESC LIMIT 1) AS last_at, "
        "(SELECT COUNT(*) FROM support s WHERE s.user_id=u.id AND s.sender='user' AND s.seen=0) AS unread "
        "FROM users u WHERE EXISTS(SELECT 1 FROM support s WHERE s.user_id=u.id) ORDER BY last_at DESC"
    ).fetchall()
    return jsonify(threads=[dict(r) for r in rows])


@app.get("/api/admin/support/<int:uid>")
@admin_required
def admin_support_get(uid):
    msgs = support_rows(uid)
    exec_write("UPDATE support SET seen=1 WHERE user_id=? AND sender='user'", (uid,))
    u = q().execute("SELECT username, paid FROM users WHERE id=?", (uid,)).fetchone()
    return jsonify(messages=msgs, username=u["username"] if u else "", paid=bool(u and u["paid"]))


@app.post("/api/admin/support/<int:uid>")
@admin_required
def admin_support_send(uid):
    d = request.get_json(silent=True) or {}
    text = (d.get("text") or "").strip()[:1500]
    if not text:
        return err("Xabar bo'sh")
    if not q().execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
        return err("Foydalanuvchi topilmadi", 404)
    exec_write(
        "INSERT INTO support(user_id, sender, text, created, seen) VALUES(?,?,?,?,0)",
        (uid, "admin", text, now_iso()),
    )
    return jsonify(ok=True)


# ---------- HOPPY ULTRA API ----------
CHALLENGES = [
    ("Bir mahsulot uchun sotuv prompti", "Mahsulot, auditoriya, foyda, ohang va CTA qatnashgan reklama promptini yozing."),
    ("8 soniyalik kino sahnasi", "Subyekt, harakat, joy, kamera, yorug'lik va uslubni o'z ichiga olgan video prompt yozing."),
    ("AI javobini tekshirish", "AI javobidagi ehtimoliy xatoni aniqlash va tekshirish uchun 3 qadamli reja yozing."),
    ("Kontent reja", "Mahalliy biznes uchun 7 kunlik kontent rejasini yaratadigan aniq prompt yozing."),
    ("Ikki modelni baholash", "Bir xil prompt bilan ikki model javobini baholash uchun 5 mezonli rubrika tuzing."),
    ("Rasm uchun prompt", "Subyekt, kompozitsiya, rang, yorug'lik, fon va vizual uslub bilan rasm prompti yozing."),
    ("Mini loyiha", "AI yordamida muammoni hal qiladigan kichik loyiha g'oyasi, foydalanuvchisi va natijasini yozing."),
]
EXAMS = {
 "ai-basics": [
  ("AI javobida ishonchli ohang bo'lsa, bu fakt ekanini anglatadimi?", ["Ha", "Yo'q, tekshirish kerak", "Faqat uzun bo'lsa"], 1),
  ("Maxfiy parolni ommaviy AI chatiga yuborish mumkinmi?", ["Ha", "Yo'q", "Faqat qisqa muddatga"], 1),
  ("Noaniq prompt odatda qanday natija beradi?", ["Noaniq javob", "Har doim mukammal javob", "Faqat jadval"], 0),
  ("Murakkab vazifani qanday berish ma'qul?", ["Bitta noaniq gap", "Bosqichlarga bo'lib", "Faqat katta harflarda"], 1),
  ("AI chiqargan muhim raqamni nima qilish kerak?", ["Darhol tarqatish", "Mustaqil manbadan tekshirish", "E'tiborsiz qoldirish"], 1),
 ],
 "prompt-pro": [
  ("Yaxshi promptning asosiy qismlaridan biri qaysi?", ["Rol", "Tasodifiy emoji", "Faqat salom"], 0),
  ("Auditoriya konteksti nima beradi?", ["Javobni moslashtiradi", "Internet tezligini oshiradi", "Modelni almashtiradi"], 0),
  ("Qaysi cheklov aniqroq?", ["Qisqa yoz", "50 so'zdan oshmasin", "Chiroyli qil"], 1),
  ("Natija formatini qanday belgilash mumkin?", ["Jadval ustunlarini aytish", "Hech narsa demaslik", "Faqat kutish"], 0),
  ("Promptni iteratsiya qilish nimani anglatadi?", ["Bir marta yuborish", "Natijani mezon bilan yaxshilash", "Tarixni o'chirish"], 1),
 ],
}

@app.get("/api/ultra/leaderboard")
@login_required
def ultra_leaderboard():
    rows=q().execute("SELECT username,xp,streak FROM users WHERE is_admin=0 ORDER BY xp DESC, id ASC LIMIT 20").fetchall()
    me=session['uid']
    rank=one("SELECT COUNT(*)+1 FROM users WHERE is_admin=0 AND xp>(SELECT xp FROM users WHERE id=?)",(me,))
    return jsonify(items=[dict(username=r['username'],xp=r['xp'],level=r['xp']//100+1,streak=r['streak']) for r in rows], rank=rank)

@app.get("/api/ultra/challenge")
@login_required
def ultra_challenge():
    day=today(); idx=dt.date.today().toordinal()%len(CHALLENGES); title,task=CHALLENGES[idx]
    done=q().execute("SELECT 1 FROM challenge_completions WHERE user_id=? AND challenge_day=?",(session['uid'],day)).fetchone()
    return jsonify(day=day,title=title,task=task,completed=bool(done),reward=15)

@app.post("/api/ultra/challenge")
@login_required
def ultra_challenge_submit():
    d=request.get_json(silent=True) or {}; answer=(d.get('answer') or '').strip()[:3000]
    if len(answer)<30: return err("Javob kamida 30 ta belgi bo'lsin")
    try:
        exec_write("INSERT INTO challenge_completions(user_id,challenge_day,answer,created) VALUES(?,?,?,?)",(session['uid'],today(),answer,now_iso()))
    except sqlite3.IntegrityError: return err("Bugungi topshiriq allaqachon bajarilgan",409)
    exec_write("UPDATE users SET xp=xp+15 WHERE id=?",(session['uid'],))
    exec_write("INSERT INTO xp_log(user_id,action,amount,day) VALUES(?,?,?,?)",(session['uid'],'challenge',15,today()))
    return jsonify(ok=True,xp=15)

@app.get("/api/ultra/exams")
@login_required
def ultra_exam_list():
    return jsonify(exams=[{"key":key,"title":title,"questions":[{"question":q,"options":opts} for q,opts,_ in EXAMS[key]]} for key,title in [("ai-basics","AI savodxonligi"),("prompt-pro","Professional prompt")]])

@app.post("/api/ultra/exams/<exam_key>")
@login_required
def ultra_exam_submit(exam_key):
    if exam_key not in EXAMS: return err("Imtihon topilmadi",404)
    d=request.get_json(silent=True) or {}; answers=d.get('answers')
    if not isinstance(answers,list) or len(answers)!=len(EXAMS[exam_key]): return err("Barcha savollarga javob bering")
    score=sum(1 for a,(_,opts,correct) in zip(answers,EXAMS[exam_key]) if type(a) is int and a==correct)
    total=len(EXAMS[exam_key]); passed=score>=4
    exec_write("INSERT INTO exam_attempts(user_id,exam_key,score,total,passed,answers,created) VALUES(?,?,?,?,?,?,?)",(session['uid'],exam_key,score,total,int(passed),__import__('json').dumps(answers),now_iso()))
    if passed:
        exec_write("UPDATE users SET xp=xp+40 WHERE id=?",(session['uid'],))
        exec_write("INSERT INTO xp_log(user_id,action,amount,day) VALUES(?,?,?,?)",(session['uid'],'exam',40,today()))
    return jsonify(score=score,total=total,passed=passed,reward=40 if passed else 0,review=[{"question":q,"correct":c,"your":answers[i]} for i,(q,opts,c) in enumerate(EXAMS[exam_key])])

@app.route("/api/ultra/prompts",methods=['GET','POST'])
@login_required
def ultra_prompts():
    uid=session['uid']
    if request.method=='GET':
        rows=q().execute("SELECT id,title,category,body,created,updated FROM saved_prompts WHERE user_id=? ORDER BY updated DESC",(uid,)).fetchall()
        return jsonify(items=[dict(r) for r in rows])
    d=request.get_json(silent=True) or {}; title=(d.get('title') or '').strip()[:100]; body=(d.get('body') or '').strip()[:5000]; cat=(d.get('category') or 'Umumiy').strip()[:40]
    if not title or len(body)<5: return err("Sarlavha va prompt matnini kiriting")
    pid=exec_write("INSERT INTO saved_prompts(user_id,title,category,body,created,updated) VALUES(?,?,?,?,?,?)",(uid,title,cat,body,now_iso(),now_iso()))
    return jsonify(ok=True,id=pid)

@app.delete("/api/ultra/prompts/<int:pid>")
@login_required
def ultra_prompt_delete(pid):
    cur=q().execute("DELETE FROM saved_prompts WHERE id=? AND user_id=?",(pid,session['uid']))
    q().commit()
    if not cur.rowcount:return err("Prompt topilmadi",404)
    return jsonify(ok=True)

@app.route("/api/ultra/portfolio",methods=['GET','POST'])
@login_required
def ultra_portfolio():
    uid=session['uid']
    if request.method=='GET':
        rows=q().execute("SELECT id,title,description,url,tags,created FROM portfolio WHERE user_id=? ORDER BY id DESC",(uid,)).fetchall()
        return jsonify(items=[dict(r) for r in rows])
    d=request.get_json(silent=True) or {}; title=(d.get('title') or '').strip()[:120]; desc=(d.get('description') or '').strip()[:1500]; url=(d.get('url') or '').strip()[:500]; tags=(d.get('tags') or '').strip()[:200]
    if not title:return err("Loyiha nomini kiriting")
    if url and not re.match(r'^https://',url):return err("Havola https:// bilan boshlansin")
    pid=exec_write("INSERT INTO portfolio(user_id,title,description,url,tags,created) VALUES(?,?,?,?,?,?)",(uid,title,desc,url,tags,now_iso()))
    return jsonify(ok=True,id=pid)

@app.delete("/api/ultra/portfolio/<int:pid>")
@login_required
def ultra_portfolio_delete(pid):
    cur=q().execute("DELETE FROM portfolio WHERE id=? AND user_id=?",(pid,session['uid'])); q().commit()
    if not cur.rowcount:return err("Loyiha topilmadi",404)
    return jsonify(ok=True)

@app.get("/api/ultra/certificate")
@login_required
def ultra_certificate():
    uid=session['uid']; prog=get_progress(uid)
    complete=all(prog.get(k,0)>=len(v) for k,v in LESSONS.items())
    if not complete:return jsonify(eligible=False,completed=sum(min(prog.get(k,0),len(v)) for k,v in LESSONS.items()),total=sum(map(len,LESSONS.values())))
    row=q().execute("SELECT cert_code,issued,course FROM certificates WHERE user_id=?",(uid,)).fetchone()
    if not row:
        code='HOPPY-'+dt.datetime.now().strftime('%y%m')+'-'+__import__('secrets').token_hex(4).upper()
        exec_write("INSERT INTO certificates(user_id,cert_code,issued,course) VALUES(?,?,?,?)",(uid,code,now_iso(),'AI Prompt Akademiyasi'))
        row=q().execute("SELECT cert_code,issued,course FROM certificates WHERE user_id=?",(uid,)).fetchone()
    return jsonify(eligible=True,username=user_public(uid)['username'],code=row['cert_code'],issued=row['issued'],course=row['course'])

@app.get("/api/ultra/live")
@login_required
def ultra_live():
    rows=q().execute("SELECT id,title,description,starts_at,meeting_url FROM live_lessons WHERE active=1 ORDER BY starts_at LIMIT 50").fetchall()
    return jsonify(items=[dict(r) for r in rows])

@app.post("/api/ultra/mentor")
@login_required
def ultra_mentor():
    d=request.get_json(silent=True) or {}; question=(d.get('question') or '').strip()[:2000]
    if not question:return err("Savol kiriting")
    client=groq_client()
    if not client:return jsonify(answer="AI Mentor hozircha ulanmagan. Administrator GROQ_API_KEY sozlagach, savollarga AI orqali javob beradi. Hozir savolingizni aniqroq yozib, kurs chatida sinab ko'ring.",connected=False)
    try:
        res=client.chat.completions.create(model=available_models(client)[0],messages=[{"role":"system","content":"Sen Hoppy AI Akademiyasining yordamchi mentori. O'zbek tilida aniq, amaliy, xavfsiz javob ber. Javobni bosqichma-bosqich ber."},{"role":"user","content":question}],max_tokens=700)
        return jsonify(answer=res.choices[0].message.content,connected=True)
    except Exception as e:
        app.logger.warning('Mentor error: %s',e); return err("Mentor vaqtincha ishlamayapti",502)

@app.get("/api/ultra/referral")
@login_required
def ultra_referral():
    uid=session['uid']; username=user_public(uid)['username']
    return jsonify(code=username,invited=one("SELECT COUNT(*) FROM referrals WHERE inviter_id=?",(uid,)),reward_xp=25)

@app.get("/api/ultra/certificate/verify/<code>")
def ultra_certificate_verify(code):
    r=q().execute("SELECT c.cert_code,c.issued,c.course,u.username FROM certificates c JOIN users u ON u.id=c.user_id WHERE c.cert_code=?",(code,)).fetchone()
    if not r:return err("Sertifikat topilmadi",404)
    return jsonify(valid=True,certificate=dict(r))


HTML = r"""<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Hoppy | AI Prompt Akademiyasi</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,500;9..144,700&family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
:root{--bg:#07080b;--s1:#0d0f14;--s2:#13161d;--s3:#1a1e27;--line:rgba(255,255,255,.08);--line2:rgba(255,255,255,.14);--txt:#f2efe9;--mut:#9b9ba8;--gold:#d4b06a;--gold2:#f3dca4;--red:#ff5468;--ok:#5fd3a1;--serif:"Fraunces",Georgia,serif;--sans:"Inter",system-ui,-apple-system,"Segoe UI",sans-serif}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;font-family:var(--sans);background:var(--bg);color:var(--txt);line-height:1.55;-webkit-font-smoothing:antialiased;min-height:100vh}
body:before{content:"";position:fixed;inset:0;background:radial-gradient(900px 500px at 85% -10%,rgba(212,176,106,.13),transparent 60%),radial-gradient(700px 500px at -10% 30%,rgba(110,90,200,.10),transparent 60%);pointer-events:none;z-index:0}
.hidden{display:none!important}
a{color:inherit}
button{font:inherit;color:var(--txt);background:var(--s2);border:1px solid var(--line2);border-radius:12px;padding:10px 18px;cursor:pointer;transition:.2s;font-weight:500}
button:hover{border-color:var(--gold);transform:translateY(-1px)}
button:disabled{opacity:.5;cursor:default;transform:none}
.gold{background:linear-gradient(135deg,var(--gold2),var(--gold));color:#1a1305;border:0;font-weight:700;box-shadow:0 8px 30px rgba(212,176,106,.25)}
.gold:hover{box-shadow:0 10px 36px rgba(212,176,106,.4)}
.ghost{background:transparent}
.sm{padding:6px 12px;font-size:13px;border-radius:9px}
input,textarea,select{font:inherit;color:var(--txt);background:var(--s1);border:1px solid var(--line2);border-radius:12px;padding:12px 14px;width:100%}
input:focus,textarea:focus,select:focus{outline:none;border-color:var(--gold);box-shadow:0 0 0 3px rgba(212,176,106,.15)}
label{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--mut);display:block;margin-bottom:6px}
.wrap{position:relative;z-index:1;max-width:1200px;margin:0 auto;padding:0 24px}
.serif{font-family:var(--serif)}
.mut{color:var(--mut)}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}

/* nav */
nav.top{position:sticky;top:0;z-index:30;background:rgba(7,8,11,.72);backdrop-filter:blur(16px);border-bottom:1px solid var(--line)}
nav.top .wrap{display:flex;align-items:center;gap:6px;height:66px}
.logo{font-family:var(--serif);font-weight:700;font-size:22px;letter-spacing:.04em;margin-right:auto;cursor:pointer;display:flex;align-items:center;gap:10px}
.logo i{width:10px;height:10px;background:var(--gold);transform:rotate(45deg);display:inline-block}
.navb{background:transparent;border:0;color:var(--mut);padding:8px 14px;border-radius:10px;position:relative}
.navb:hover,.navb.on{color:var(--txt);background:var(--s2);transform:none}
.badge{position:absolute;top:2px;right:2px;background:var(--red);color:#fff;font-size:11px;font-weight:700;min-width:18px;height:18px;border-radius:9px;display:flex;align-items:center;justify-content:center;padding:0 5px}
#menuBtn{display:none}

/* hero */
.hero{padding:90px 0 60px;display:grid;grid-template-columns:1.15fr .85fr;gap:50px;align-items:center}
.eyebrow{font-size:12px;letter-spacing:.22em;color:var(--gold);font-weight:600;margin-bottom:22px}
.hero h1{font-family:var(--serif);font-weight:700;font-size:clamp(52px,8vw,108px);line-height:.95;margin:0 0 26px;background:linear-gradient(180deg,#fff 20%,var(--gold2));-webkit-background-clip:text;background-clip:text;color:transparent}
.hero p.lead{font-size:clamp(18px,2vw,22px);color:#cfcdd6;max-width:560px;margin:0 0 34px}
.hero .cta{display:flex;gap:14px;flex-wrap:wrap}
.hero .cta button{padding:15px 28px;font-size:16px;border-radius:14px}
.mock{background:linear-gradient(180deg,var(--s2),var(--s1));border:1px solid var(--line2);border-radius:22px;padding:22px;box-shadow:0 40px 100px rgba(0,0,0,.5);display:flex;flex-direction:column;gap:12px}
.mock .bar{display:flex;gap:6px;margin-bottom:4px}
.mock .bar i{width:10px;height:10px;border-radius:50%;background:var(--s3)}
.mb{padding:12px 15px;border-radius:14px;font-size:14.5px;max-width:92%}
.mb.u{align-self:flex-end;background:rgba(212,176,106,.14);border:1px solid rgba(212,176,106,.3)}
.mb.t{align-self:flex-start;background:var(--s3);border-left:3px solid var(--gold)}
.mb.t.r{border-left-color:var(--red)}
.sec{padding:70px 0}
.sec h2{font-family:var(--serif);font-weight:700;font-size:clamp(32px,4.5vw,52px);margin:0 0 12px;line-height:1.05}
.sec .sub{color:var(--mut);max-width:620px;margin:0 0 40px;font-size:17px}
.grid5{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:16px}
.card{background:linear-gradient(180deg,var(--s2),var(--s1));border:1px solid var(--line);border-radius:20px;padding:24px;transition:.25s}
.card:hover{border-color:rgba(212,176,106,.4);transform:translateY(-3px)}
.card .n{font-family:var(--serif);font-size:44px;color:var(--gold);line-height:1;margin-bottom:14px;opacity:.9}
.card h3{margin:0 0 8px;font-size:18px}
.card p{margin:0;color:var(--mut);font-size:14.5px}
.grid3{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}
.price{max-width:520px;margin:0 auto;text-align:center;padding:44px 36px;border-radius:28px;background:linear-gradient(180deg,#171a22,#0d0f14);border:1px solid rgba(212,176,106,.5);box-shadow:0 0 90px rgba(212,176,106,.14)}
.price .amt{font-family:var(--serif);font-size:72px;font-weight:700;line-height:1;background:linear-gradient(180deg,#fff,var(--gold2));-webkit-background-clip:text;background-clip:text;color:transparent}
.price ul{list-style:none;padding:0;margin:26px 0;text-align:left;display:flex;flex-direction:column;gap:11px}
.price li:before{content:"◆";color:var(--gold);margin-right:12px;font-size:11px}
footer{padding:40px 0 60px;color:var(--mut);font-size:14px;border-top:1px solid var(--line);margin-top:40px}

/* modal */
.modal{position:fixed;inset:0;z-index:60;background:rgba(3,4,6,.78);backdrop-filter:blur(8px);display:flex;align-items:center;justify-content:center;padding:18px}
.mbox{width:min(460px,100%);max-height:92vh;overflow:auto;background:linear-gradient(180deg,var(--s2),var(--s1));border:1px solid var(--line2);border-radius:24px;padding:30px;display:flex;flex-direction:column;gap:14px;animation:pop .25s ease}
.mbox.wide{width:min(760px,100%)}
@keyframes pop{from{opacity:0;transform:translateY(14px) scale(.98)}to{opacity:1;transform:none}}
.mbox h3{font-family:var(--serif);font-size:30px;margin:0}
.tabs{display:flex;gap:6px;background:var(--s1);padding:5px;border-radius:12px;border:1px solid var(--line)}
.tabs button{flex:1;border:0;background:transparent}
.tabs button.on{background:var(--s3)}
.err{color:var(--red);font-size:14px;min-height:18px}
.steps{display:flex;flex-direction:column;gap:12px}
.step{display:flex;gap:14px;align-items:flex-start}
.step b{flex:0 0 30px;height:30px;border-radius:50%;background:rgba(212,176,106,.15);color:var(--gold);display:flex;align-items:center;justify-content:center;font-size:14px}
.cardbox{background:var(--s1);border:1px dashed rgba(212,176,106,.5);border-radius:14px;padding:14px;text-align:center;font-size:20px;letter-spacing:.08em;color:var(--gold2);margin-top:8px}

/* views */
.view{position:relative;z-index:1}
.page{padding:36px 0 60px}
.page h2{font-family:var(--serif);font-size:38px;margin:0 0 6px}

/* learn */
.learn{display:grid;grid-template-columns:310px 1fr;gap:18px;height:calc(100vh - 66px);height:calc(100dvh - 66px);padding:18px 24px;max-width:1500px;margin:0 auto}
.side{display:flex;flex-direction:column;gap:14px;overflow-y:auto;min-height:0}
.panel{background:linear-gradient(180deg,var(--s2),var(--s1));border:1px solid var(--line);border-radius:20px;padding:18px}
.teacher{display:flex;align-items:center;gap:16px}
.avatar{position:relative;width:84px;height:84px;flex:0 0 84px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-family:var(--serif);font-size:34px;font-weight:700;color:var(--gold2);background:var(--s1)}
.avatar:before{content:"";position:absolute;inset:-3px;border-radius:50%;background:conic-gradient(from 0deg,var(--gold),transparent 40%,var(--gold));animation:spin 6s linear infinite;z-index:-1}
.avatar:after{content:"";position:absolute;inset:0;border-radius:50%;background:var(--s1);z-index:-1}
@keyframes spin{to{transform:rotate(360deg)}}
.avatar.angry:before,.avatar.shout:before{background:conic-gradient(from 0deg,var(--red),transparent 40%,var(--red));animation-duration:1.2s}
.avatar.angry,.avatar.shout{color:var(--red);animation:rage .25s infinite}
@keyframes rage{0%,100%{transform:translateX(0)}25%{transform:translateX(-2px)}75%{transform:translateX(2px)}}
.wave{display:flex;gap:3px;align-items:center;height:24px;margin-top:6px}
.wave i{width:3px;height:5px;background:var(--gold);border-radius:2px}
.talking .wave i{animation:wv .5s ease-in-out infinite alternate}
.wave i:nth-child(2){animation-delay:.1s!important}.wave i:nth-child(3){animation-delay:.2s!important}.wave i:nth-child(4){animation-delay:.3s!important}.wave i:nth-child(5){animation-delay:.15s!important}
@keyframes wv{to{height:22px}}
#moodTxt{font-size:13.5px;color:var(--mut);margin-top:2px}
#moodTxt.red{color:var(--red)}
.mod{border:1px solid var(--line);border-radius:14px;margin-top:8px;overflow:hidden}
.mod .mh{display:flex;align-items:center;gap:10px;padding:11px 13px;cursor:pointer;background:var(--s1)}
.mod.on .mh{background:var(--s3)}
.mod .mn{font-family:var(--serif);color:var(--gold);width:26px}
.mod .mt{flex:1;font-weight:600;font-size:14.5px}
.mod .mp{font-size:12px;color:var(--mut)}
.mod .ls{padding:6px 13px 10px;display:flex;flex-direction:column;gap:6px;font-size:13px;color:var(--mut)}
.ls div{display:flex;gap:8px}
.ls .d{color:var(--ok)}.ls .c{color:var(--gold2)}.ls .c span{font-weight:600}
.mini{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;text-align:center}
.mini b{display:block;font-family:var(--serif);font-size:24px;color:var(--gold2)}
.mini span{font-size:11px;color:var(--mut);text-transform:uppercase;letter-spacing:.05em}
.bar2{height:7px;background:var(--s1);border-radius:6px;overflow:hidden;margin-top:6px}
.bar2 i{display:block;height:100%;background:linear-gradient(90deg,var(--gold),var(--gold2));width:0;transition:width .6s}
.chatcol{display:flex;flex-direction:column;gap:12px;min-height:0}
#chat{flex:1;overflow-y:auto;padding:22px;display:flex;flex-direction:column;gap:14px;min-height:0;background:linear-gradient(180deg,var(--s2),var(--s1));border:1px solid var(--line);border-radius:20px}
.msg{max-width:78%;padding:13px 17px;border-radius:16px;white-space:pre-wrap;line-height:1.6;word-wrap:break-word;animation:in .25s ease;font-size:15.5px}
@keyframes in{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.msg.user{align-self:flex-end;background:rgba(212,176,106,.14);border:1px solid rgba(212,176,106,.32)}
.msg.bot{align-self:flex-start;background:var(--s3);border-left:3px solid var(--gold)}
.msg.bot.angry{border-left-color:var(--red);background:#2a1519}
#composer{display:flex;gap:10px;align-items:flex-end}
#inp{resize:none;min-height:50px;max-height:150px}
#send{min-height:50px;padding:0 26px}
#mic{min-height:50px}
#mic.rec{background:#7a1f35;border-color:var(--red)}
.toast{position:fixed;bottom:26px;left:50%;transform:translateX(-50%);background:var(--s3);border:1px solid var(--gold);padding:12px 20px;border-radius:14px;z-index:90;animation:in .25s ease;box-shadow:0 14px 40px rgba(0,0,0,.5)}
.toast.bad{border-color:var(--red)}
#flash{position:fixed;inset:0;background:radial-gradient(circle,rgba(255,60,80,.35),transparent 70%);pointer-events:none;opacity:0;z-index:80}
#flash.go{animation:fl .6s ease-out}
@keyframes fl{0%{opacity:1}100%{opacity:0}}

/* support */
.sup{display:flex;flex-direction:column;gap:12px;height:calc(100vh - 290px);min-height:380px}
.thread{flex:1;overflow-y:auto;padding:20px;display:flex;flex-direction:column;gap:12px;background:linear-gradient(180deg,var(--s2),var(--s1));border:1px solid var(--line);border-radius:20px}
.sb{max-width:75%;padding:11px 15px;border-radius:15px;white-space:pre-wrap;word-wrap:break-word;font-size:15px}
.sb.me{align-self:flex-end;background:rgba(212,176,106,.14);border:1px solid rgba(212,176,106,.32)}
.sb.other{align-self:flex-start;background:var(--s3)}
.sb img{max-width:240px;border-radius:10px;display:block;margin-top:6px;cursor:pointer}
.sb small{display:block;color:var(--mut);font-size:11px;margin-top:5px}
.note{background:rgba(212,176,106,.08);border:1px solid rgba(212,176,106,.25);border-radius:16px;padding:16px;margin-bottom:14px;font-size:14.5px;color:#d8d5de}

/* stats & admin */
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px}
.kpi{padding:20px}
.kpi .k{font-size:12px;color:var(--mut);text-transform:uppercase;letter-spacing:.06em}
.kpi .v{font-family:var(--serif);font-size:38px;font-weight:700;margin:4px 0 2px;color:var(--gold2)}
.kpi .s{font-size:13px;color:var(--mut)}
.wk{display:flex;align-items:flex-end;gap:10px;height:150px;padding-top:10px}
.wk div{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;gap:6px;font-size:11px;color:var(--mut)}
.wk i{display:block;width:100%;border-radius:8px 8px 3px 3px;background:linear-gradient(180deg,var(--gold2),var(--gold));min-height:4px;transition:height .6s}
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;color:var(--mut);font-weight:500;font-size:12px;text-transform:uppercase;letter-spacing:.05em;padding:10px 12px;border-bottom:1px solid var(--line)}
td{padding:11px 12px;border-bottom:1px solid var(--line)}
.tag{display:inline-block;padding:3px 10px;border-radius:20px;font-size:12px;font-weight:600}
.tag.ok{background:rgba(95,211,161,.15);color:var(--ok)}.tag.no{background:rgba(255,255,255,.07);color:var(--mut)}
.scrollx{overflow-x:auto}
.two{display:grid;grid-template-columns:300px 1fr;gap:14px}
.tl{display:flex;flex-direction:column;gap:8px;max-height:560px;overflow-y:auto}
.ti{padding:12px 14px;border:1px solid var(--line);border-radius:14px;cursor:pointer;background:var(--s1)}
.ti.on{border-color:var(--gold)}
.ti b{display:flex;justify-content:space-between;gap:8px}
.ti span{color:var(--mut);font-size:13px;display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.empty{color:var(--mut);padding:30px;text-align:center}

@media (max-width:900px){
  .hero{grid-template-columns:1fr;padding-top:50px}
  .learn{display:flex;flex-direction:column;height:auto;padding:12px;gap:14px}
  .chatcol{order:-1}
  .side{max-height:none;overflow:visible}
  #chat{min-height:58vh;max-height:68vh;padding:14px}
  #composer{position:sticky;bottom:0;background:var(--bg);padding:8px 0 10px;z-index:5}
  #send{padding:0 16px}
  .hero{padding:40px 0 30px;gap:30px}
  .hero .cta button{width:100%}
  .sec{padding:44px 0}
  .price{padding:34px 20px}
  .price .amt{font-size:56px}
  .sup{height:calc(100dvh - 330px);min-height:340px}
  .wrap{padding:0 16px}
  .page h2{font-size:30px}
  .mbox{padding:22px}
  input,textarea,select{font-size:16px}
  .two{grid-template-columns:1fr}
  .msg,.sb{max-width:92%}
  #menuBtn{display:inline-block}
  nav.top .links{display:none;position:absolute;top:66px;left:0;right:0;background:var(--s1);border-bottom:1px solid var(--line);padding:10px 16px;flex-direction:column}
  nav.top .links.open{display:flex}
}
nav.top .links{display:flex;gap:4px;align-items:center}

/* ---- Telefon uchun qulaylik va aniq yo'l-yo'riq ---- */
.lessonbar{background:rgba(212,176,106,.1);border:1px solid rgba(212,176,106,.3);border-radius:14px;padding:12px 14px;font-size:15px;line-height:1.4}
.lessonbar b{color:var(--gold2)}
.quick{display:flex;gap:8px;flex-wrap:wrap}
.quick button{font-size:14px;padding:9px 14px;border-radius:20px}
#bnav{display:none}
@media (max-width:900px){
  body{padding-bottom:70px}
  #bnav{display:flex;position:fixed;bottom:0;left:0;right:0;z-index:40;background:rgba(13,15,20,.97);backdrop-filter:blur(14px);border-top:1px solid var(--line);padding:6px 6px calc(6px + env(safe-area-inset-bottom))}
  #bnav button{flex:1;border:0;background:transparent;color:var(--mut);display:flex;flex-direction:column;align-items:center;gap:2px;font-size:11px;padding:6px 2px;position:relative;border-radius:10px}
  #bnav button .i{font-size:21px;line-height:1}
  #bnav button.on{color:var(--gold2);background:var(--s2)}
  #bnav .badge{top:0;right:14%}
  #menuBtn{display:none!important}
  nav.top .wrap{height:56px}
  nav.top .links{display:flex!important;position:static;background:none;border:0;padding:0}
  nav.top .links .navb{display:none}
  #composer{bottom:64px}
  .toast{bottom:84px;max-width:92%}
  .lessonbar{font-size:14px}
  .learn{padding-top:8px}
  .teacher .avatar{width:64px;height:64px;flex-basis:64px;font-size:26px}
}
</style>
</head>
<body>
<div id="flash"></div>

<div id="bnav">
  <button data-go="home"><span class="i">🏠</span>Bosh</button>
  <button data-go="learn"><span class="i">📚</span>Dars</button>
  <button data-go="support"><span class="i">💬</span>Murojaat<span class="badge hidden" id="bSup2">0</span></button>
  <button data-go="profile"><span class="i">👤</span>Profil</button>
  <button data-go="hub"><span class="i">🚀</span>Ultra</button>
  <button class="hidden" data-go="admin" id="bnAdmin"><span class="i">⚙️</span>Admin</button>
</div>

<nav class="top">
  <div class="wrap">
    <div class="logo" data-go="home"><i></i>HOPPY</div>
    <div class="links" id="links">
      <button class="navb on" data-go="home">Bosh sahifa</button>
      <button class="navb" data-go="learn">Dars</button>
      <button class="navb" data-go="support">Murojaat<span class="badge hidden" id="bSup">0</span></button>
      <button class="navb" data-go="profile">Profil</button>
      <button class="navb" data-go="hub">Ultra markaz</button>
      <button class="navb hidden" data-go="admin" id="navAdmin">Admin<span class="badge hidden" id="bAdm">0</span></button>
      <button class="gold sm" id="loginBtn">Kirish</button>
      <button class="ghost sm hidden" id="logoutBtn">Chiqish</button>
    </div>
    <button class="sm ghost" id="menuBtn" aria-label="Menyu">☰</button>
  </div>
</nav>

<!-- HOME -->
<section class="view" id="v-home">
  <div class="wrap">
    <div class="hero">
      <div>
        <div class="eyebrow">AI PROMPT AKADEMIYASI</div>
        <h1>Xush kelibsiz.</h1>
        <p class="lead">Siz bu yerda AI promptini to'liq yozishni va AI lar bilan ishlashni o'rgatamiz. Noldan boshlab, qattiq ustoz nazorati ostida, video yaratishgacha.</p>
        <div class="cta">
          <button class="gold" data-go="learn">Darsni boshlash</button>
          <button id="payHero">150 000 so'm: to'lov qilish</button>
        </div>
      </div>
      <div class="mock">
        <div class="bar"><i></i><i></i><i></i></div>
        <div class="mb u">Menga chiroyli video yasab ber.</div>
        <div class="mb t r">Senga necha marta gapirishim kerak, dalba! "Chiroyli" degani nima? Kim, qayerda, nima qilyapti? Qayta yoz.</div>
        <div class="mb u">Kechqurun Samarqand Registonida yolg'iz sayyoh sekin yurib boradi, kamera orqasidan kuzatadi.</div>
        <div class="mb t">Mana endi to'g'ri yozding, barakalla. Joy bor, harakat bor, kamera bor. Davom etamiz.</div>
      </div>
    </div>

    <div class="sec">
      <h2>Yo'l xaritasi</h2>
      <p class="sub">Besh bosqich. Har bosqich darslarga bo'lingan, har darsda vazifa. Vazifani to'g'ri bajarmasang keyingisiga o'tmaysan.</p>
      <div class="grid5" id="roadmap"></div>
    </div>

    <div class="sec">
      <h2>Ustoz qanday o'qitadi</h2>
      <p class="sub">Bu yumshoq kurs emas. Natija kerak bo'lsa, qat'iy tartib kerak.</p>
      <div class="grid3">
        <div class="card"><h3>Qattiq tekshiruv</h3><p>Bitta xato qilsang ustoz jahli chiqadi, xatoni aniq ko'rsatadi va to'g'ri yozdiradi. To'g'ri yozsang maqtaydi.</p></div>
        <div class="card"><h3>Tiniq o'zbek ovozi</h3><p>Ustoz javoblarini haqiqiy o'zbekcha ovozda o'qiydi. Tinglab ham o'rganasan, mikrofon bilan javob ham berasan.</p></div>
        <div class="card"><h3>Chuqur va bosqichma-bosqich</h3><p>Har dars oddiy gapdan boshlanadi: nima, nega, yaxshi va yomon misol, keyin amaliy vazifa.</p></div>
      </div>
    </div>

    <div class="sec" id="pricing">
      <div class="price">
        <div class="eyebrow">TO'LIQ KURS</div>
        <div class="amt">150 000</div>
        <div class="mut">so'm, bir marta to'lov</div>
        <ul>
          <li><span id="cfgLessons">29</span> ta dars, 5 ta bosqich</li>
          <li>Prompt yozish 0 dan, o'zbek tilida</li>
          <li>Flow bilan AI video yaratish</li>
          <li>Qattiq ustoz va tiniq o'zbek ovozi</li>
          <li>Dars chatiga yozish: to'lovdan keyin ochiladi</li>
          <li>Administrator bilan to'g'ridan-to'g'ri aloqa</li>
        </ul>
        <button class="gold" id="payBtn" style="width:100%;padding:16px;font-size:17px">To'lov qilish</button>
        <div class="mut" style="margin-top:14px;font-size:14px">Sotib olmoqchimisiz? "Murojaat" bo'limida yozing.</div>
      </div>
    </div>
    <footer>© Hoppy. AI Prompt Akademiyasi. Ultra markaz: reyting, challenge, imtihon, prompt kutubxonasi, portfolio, AI mentor va sertifikat.</footer>
  </div>
</section>

<!-- LEARN -->
<section class="view hidden" id="v-learn">
  <div class="learn">
    <div class="side">
      <div class="panel">
        <div class="teacher" id="teacher">
          <div class="avatar neutral" id="avatar">H</div>
          <div>
            <b>Ustoz Hoppy</b>
            <div id="moodTxt">Boshlaymizmi? Vaqtimni olma.</div>
            <div class="wave"><i></i><i></i><i></i><i></i><i></i></div>
          </div>
        </div>
      </div>
      <div class="panel">
        <div class="mini">
          <div><b id="lvl">1</b><span>Daraja</span></div>
          <div><b id="xp">0</b><span>XP</span></div>
          <div><b id="streak">0</b><span>Streak</span></div>
        </div>
        <div class="mut" style="font-size:13px;margin-top:12px" id="goalTxt">Bugun: 0 / 10 faollik</div>
        <div class="bar2"><i id="goalFill"></i></div>
      </div>
      <div class="panel">
        <div style="font-weight:600;margin-bottom:4px">Kurs dasturi</div>
        <div id="curr"></div>
      </div>
      <div class="panel row">
        <button class="sm" id="speakBtn">Ovoz: yoqilgan</button>
        <button class="sm" id="fxBtn">Effekt: yoqilgan</button>
      </div>
    </div>
    <div class="chatcol">
      <div class="row">
        <select id="model" class="hidden"></select>
        <button class="sm gold" id="helpBtn" type="button">❓ Qanday ishlaydi?</button>
        <button class="sm" id="clearChat">Ekranni tozalash</button>
      </div>
      <div class="lessonbar" id="lessonBar"></div>
      <div id="chat"></div>
      <div class="note hidden" id="lockBox" style="margin:0">
        <b>Chatga yozish yopiq.</b> Kursga kirish uchun 150 000 so'm to'lang, keyin "Murojaat" bo'limida <b>"To'ladim"</b> deb yozing va chek rasmini yuboring. Administrator tasdiqlagach chat ochiladi.
        <div style="margin-top:10px" class="row"><button class="sm gold" id="lockPay" type="button">To'lov qilish</button><button class="sm" id="lockSup" type="button">Murojaatga o'tish</button></div>
      </div>
      <div class="quick" id="quick"></div>
      <form id="composer">
        <button id="mic" type="button" title="Gapirish">🎤</button>
        <textarea id="inp" rows="1" placeholder="Javobingizni yozing yoki 🎤 bosib gapiring (Enter: yuborish)"></textarea>
        <button id="send" class="gold" type="submit">Yuborish</button>
      </form>
    </div>
  </div>
</section>

<!-- SUPPORT -->
<section class="view hidden" id="v-support">
  <div class="wrap page">
    <h2>Murojaat</h2>
    <p class="mut" style="margin:0 0 18px">Administrator bilan to'g'ridan-to'g'ri yozishing mumkin. Javob kelganda bu yerda ko'rinadi.</p>
    <div class="note">Dars chatiga faqat to'lov qilganlar yoza oladi. <b>150 000 so'm</b>ni to'lang, so'ng shu yerga <b>"To'ladim"</b> deb yozing va chek rasmini yuboring. Administrator tekshirib, kursni ochadi va sizga xabar yozadi.
      <div style="margin-top:10px" class="row"><button class="sm gold" id="buyMsg">Sotib olmoqchiman</button> <button class="sm gold" id="paidMsg">To'ladim</button> <button class="sm" id="payInfo">To'lov rekvizitlari</button></div></div>
    <div class="sup">
      <div class="thread" id="supThread"></div>
      <form id="supForm" class="row" style="flex-wrap:nowrap">
        <label class="sm" style="margin:0;cursor:pointer;border:1px solid var(--line2);border-radius:9px;padding:12px 14px;text-transform:none;letter-spacing:0;font-size:14px;color:var(--txt)">📎 Chek<input type="file" id="supFile" accept="image/jpeg,image/png,image/webp" class="hidden"></label>
        <input id="supText" placeholder="Xabar yozing..." maxlength="1500">
        <button class="gold" type="submit">Yuborish</button>
      </form>
      <div class="mut" id="fileName" style="font-size:13px"></div>
    </div>
  </div>
</section>

<!-- PROFILE -->
<section class="view hidden" id="v-profile">
  <div class="wrap page">
    <h2>Profil va statistika</h2>
    <p class="mut" id="payState" style="margin:0 0 20px"></p>
    <div class="kpis">
      <div class="card kpi"><div class="k">Daraja</div><div class="v" id="pLvl">1</div></div>
      <div class="card kpi"><div class="k">Streak (kun)</div><div class="v" id="pStreak">0</div></div>
      <div class="card kpi"><div class="k">O'tilgan darslar</div><div class="v" id="pLessons">0</div><div class="s" id="pLessonsT"></div></div>
      <div class="card kpi"><div class="k">Xabarlar</div><div class="v" id="pMsgs">0</div></div>
    </div>
    <div class="card" style="margin-top:16px"><div class="k mut" style="font-size:12px;text-transform:uppercase;letter-spacing:.06em">So'nggi 7 kun (XP)</div><div class="wk" id="pWeek"></div></div>
    <div class="card" style="margin-top:16px;max-width:360px">
      <label for="goalIn">Kunlik maqsad (faollik)</label>
      <div class="row" style="flex-wrap:nowrap"><input id="goalIn" type="number" min="1" max="100" value="10"><button id="saveSettings" class="gold">Saqlash</button></div>
    </div>
  </div>
</section>

<!-- ULTRA HUB -->
<section class="view hidden" id="v-hub">
 <div class="wrap page">
  <h2>Hoppy Ultra markaz</h2><p class="mut">Bilimingizni sinang, promptlaringizni saqlang, loyihalaringizni yig'ing va reytingda o'sing.</p>
  <div class="grid3" style="margin:18px 0">
   <div class="card"><h3>🏆 Reyting</h3><div id="ulRank" class="kpi v">—</div><div id="ulBoard"></div></div>
   <div class="card"><h3>⚡ Kunlik challenge</h3><b id="chTitle">Yuklanmoqda...</b><p id="chTask" class="mut"></p><textarea id="chAnswer" rows="4" placeholder="Javobingiz (kamida 30 belgi)..."></textarea><button class="gold" id="chSubmit">Topshirish (+15 XP)</button><p id="chState" class="mut"></p></div>
   <div class="card"><h3>🎓 Sertifikat</h3><p id="certState" class="mut">Kursni yakunlaganingizdan keyin sertifikat shu yerda chiqadi.</p><button id="certBtn">Tekshirish</button></div>
  </div>
  <div class="grid3">
   <div class="card"><h3>🧠 Imtihonlar</h3><select id="examPick"><option value="ai-basics">AI savodxonligi</option><option value="prompt-pro">Professional prompt</option></select><div id="examArea" class="mut" style="margin:12px 0">5 savolli imtihonni boshlang.</div><button class="gold" id="examStart">Imtihonni boshlash</button><button id="examSubmit" class="hidden">Javoblarni yuborish</button><p id="examResult"></p></div>
   <div class="card"><h3>📚 Prompt kutubxonasi</h3><input id="prTitle" placeholder="Prompt nomi"><input id="prCat" placeholder="Kategoriya (SMM, video...)" style="margin-top:8px"><textarea id="prBody" rows="4" placeholder="Prompt matni..." style="margin-top:8px"></textarea><button class="gold" id="prSave" style="margin-top:8px">Saqlash</button><div id="prList" style="margin-top:12px"></div></div>
   <div class="card"><h3>🗂 Portfolio</h3><input id="poTitle" placeholder="Loyiha nomi"><textarea id="poDesc" rows="3" placeholder="Qisqacha tavsif" style="margin-top:8px"></textarea><input id="poUrl" placeholder="https://... (ixtiyoriy)" style="margin-top:8px"><input id="poTags" placeholder="Teglar" style="margin-top:8px"><button class="gold" id="poSave" style="margin-top:8px">Loyihani qo'shish</button><div id="poList" style="margin-top:12px"></div></div>
  </div>
  <div class="grid3" style="margin-top:16px">
   <div class="card"><h3>🤖 AI Mentor</h3><textarea id="mentorQ" rows="3" placeholder="AI, prompt yoki loyihangiz haqida savol... "></textarea><button class="gold" id="mentorAsk" style="margin-top:8px">Mentordan so'rash</button><p id="mentorA" style="white-space:pre-wrap"></p></div>
   <div class="card"><h3>🎁 Taklif havolasi</h3><p class="mut">Do'stingizni taklif qiling. U sizning login kodingiz bilan ro'yxatdan o'tsa, sizga 25 XP beriladi.</p><b id="refCode">—</b><p id="refCount" class="mut"></p><button id="refCopy">Kodni nusxalash</button></div>
   <div class="card"><h3>📡 Jonli darslar</h3><div id="liveList" class="mut">Hozircha jadval kiritilmagan.</div><p class="mut">Administrator jadvalni bazaga qo'shganda shu yerda ko'rinadi.</p></div>
  </div>
 </div>
</section>

<!-- ADMIN -->
<section class="view hidden" id="v-admin">
  <div class="wrap page">
    <h2>Administrator paneli</h2>
    <div class="tabs" style="max-width:480px;margin:14px 0 22px">
      <button class="on" data-at="ov">Umumiy</button>
      <button data-at="us">Foydalanuvchilar</button>
      <button data-at="su">Murojaatlar</button>
    </div>
    <div id="at-ov"></div>
    <div id="at-us" class="hidden"></div>
    <div id="at-su" class="hidden"></div>
  </div>
</section>

<!-- HELP modal -->
<div class="modal hidden" id="helpModal">
  <div class="mbox">
    <h3>Qanday o'qiladi?</h3>
    <div class="steps">
      <div class="step"><b>1</b><div>Pastdagi katakka <b>"boshlaymiz"</b> deb yozing yoki <b>Boshlaymiz</b> tugmasini bosing. Ustoz darsni tushuntiradi.</div></div>
      <div class="step"><b>2</b><div>Ustoz vazifa beradi. Javobni o'zingiz yozing yoki 🎤 ni bosib gapiring.</div></div>
      <div class="step"><b>3</b><div>To'g'ri bo'lsa <b>Davom</b> tugmasini bosing, keyingi dars ochiladi. Xato bo'lsa ustoz qayta yozdiradi.</div></div>
      <div class="step"><b>?</b><div>Tushunmasangiz <b>Tushunmadim</b> tugmasini bosing, ustoz oddiyroq tushuntiradi.</div></div>
      <div class="step"><b>💬</b><div>Chat yopiq bo'lsa: <b>Murojaat</b> bo'limida to'lov qiling va chek rasmini yuboring.</div></div>
    </div>
    <button class="gold" data-close="helpModal" style="padding:14px">Tushundim</button>
  </div>
</div>

<!-- AUTH modal -->
<div class="modal hidden" id="authModal">
  <div class="mbox">
    <h3>Kirish</h3>
    <div class="mut" style="font-size:14px">Hisobingizga kiring yoki yangisini oching.</div>
    <div class="tabs"><button id="tLogin" class="on">Kirish</button><button id="tReg">Ro'yxatdan o'tish</button></div>
    <form id="authForm" style="display:flex;flex-direction:column;gap:12px">
      <div><label for="aU">Login</label><input id="aU" autocomplete="username" required minlength="3" maxlength="20"></div>
      <div><label for="aP">Parol</label><input id="aP" type="password" autocomplete="current-password" required minlength="6" maxlength="128"></div>
      <div class="err" id="authErr"></div>
      <button class="gold" id="authBtn" type="submit" style="padding:14px">Kirish</button>
    </form>
    <button class="ghost sm" data-close="authModal">Yopish</button>
  </div>
</div>

<!-- PAY modal -->
<div class="modal hidden" id="payModal">
  <div class="mbox">
    <h3>To'lov qiling: 150 000 so'm</h3>
    <div class="mut" id="payLead">Kursga to'liq kirish uchun to'lov qiling.</div>
    <div class="steps">
      <div class="step"><b>1</b><div>150 000 so'mni quyidagi kartaga o'tkazing.<div class="cardbox" id="payCard">Rekvizitlar "Murojaat" bo'limida beriladi</div><div class="mut" id="payHolder" style="font-size:13px;margin-top:6px"></div></div></div>
      <div class="step"><b>2</b><div>"Murojaat" bo'limiga o'ting va chek rasmini yuboring.</div></div>
      <div class="step"><b>3</b><div>Administrator tekshiradi, kursni ochadi va sizga xabar yozadi.</div></div>
    </div>
    <button class="gold" id="goSupport" style="padding:14px">Murojaatga o'tish</button>
    <button class="ghost sm" data-close="payModal">Yopish</button>
  </div>
</div>

<!-- Admin chat view modal -->
<div class="modal hidden" id="chatModal">
  <div class="mbox wide">
    <h3 id="cmTitle">Suhbat</h3>
    <select id="cmMode"></select>
    <div class="thread" id="cmBody" style="max-height:50vh"></div>
    <button class="ghost sm" data-close="chatModal">Yopish</button>
  </div>
</div>

<script>
const $ = id => document.getElementById(id);
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
const fmt = n => String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');

const LABEL = {
  happy: "Bo'ldi, yomon emas", proud: "Mana endi to'g'ri", neutral: "Boshlaymizmi? Vaqtimni olma.",
  angry: "Yana xato qilding!", shout: "Miyangni ishlat!", talking: "Ustoz gapiryapti..."
};
const INTRO = {
  ai: "Men Hoppy, ustozing. Birinchi bosqich: AI bilan to'g'ri ishlash. 'Boshlaymiz' deb yoz. Eslatib qo'yaman: xato qilsang, ayamayman.",
  prompt: "Prompt yozishni noldan o'rgatamiz. Tayyor bo'lsang 'boshlaymiz' deb yoz.",
  video: "Video prompt bosqichi. Prompt yozishni bilmasang bu yerga kelma. Bilsang 'boshlaymiz' deb yoz.",
  flow: "Flow bosqichi. Oldingi bosqichlarni o'tgan bo'lishing kerak. 'Boshlaymiz' deb yoz.",
  arena: "Arena bosqichi. 'Boshlaymiz' deb yoz."
};
const MODE_NAME = {ai: "AI bilan ishlash", prompt: "Prompt yozish", video: "Video prompt", flow: "Flow", arena: "Arena"};

let user = null, cfg = {price: 150000, card: '', holder: '', free: 3, lessons: 29};
let mode = localStorage.getItem('hoppy_mode') || 'ai';
if (!MODE_NAME[mode]) mode = 'ai';
let fx = localStorage.getItem('hoppy_fx') !== '0', speakOn = localStorage.getItem('hoppy_speak') !== '0';
let busy = false, curMood = 'neutral', audio = null, actx = null, authMode = 'login';
let curr = [], lastUnread = 0, lastPaid = null, pollT = null, adminThread = null, curView = 'home';

async function api(path, body, method) {
  const r = await fetch(path, {
    method: method || (body === undefined ? 'GET' : 'POST'),
    headers: {'Content-Type': 'application/json'},
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  let j = {};
  try { j = await r.json(); } catch (e) {}
  if (r.status === 401) { onLoggedOut(); openAuth(); throw new Error('login'); }
  if (r.status === 402) { openPay(true); throw new Error('paywall'); }
  if (!r.ok) throw new Error(j.error || 'Xato yuz berdi');
  return j;
}
function toast(msg, bad) {
  const t = el('div', 'toast' + (bad ? ' bad' : ''), msg);
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 3200);
}
function beep(f, d, type, v) {
  if (!fx) return;
  try {
    actx = actx || new (window.AudioContext || window.webkitAudioContext)();
    const o = actx.createOscillator(), g = actx.createGain();
    o.type = type; o.frequency.value = f;
    g.gain.setValueAtTime(v, actx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.001, actx.currentTime + d);
    o.connect(g).connect(actx.destination);
    o.start(); o.stop(actx.currentTime + d);
  } catch (e) {}
}
function show(id) { $(id).classList.remove('hidden'); }
function hide(id) { $(id).classList.add('hidden'); }

// ---------- Navigatsiya ----------
function go(v) {
  if (v !== 'home' && !user) { openAuth(); return; }
  if (v === 'admin' && !(user && user.admin)) return;
  curView = v;
  document.querySelectorAll('.view').forEach(x => x.classList.toggle('hidden', x.id !== 'v-' + v));
  document.querySelectorAll('.navb').forEach(b => b.classList.toggle('on', b.dataset.go === v));
  document.querySelectorAll('#bnav button').forEach(b => b.classList.toggle('on', b.dataset.go === v));
  $('links').classList.remove('open');
  window.scrollTo(0, 0);
  if (v === 'learn') loadLearn();
  if (v === 'support') loadSupport();
  if (v === 'profile') loadProfile();
  if (v === 'hub') loadUltraHub();
  if (v === 'admin') loadAdmin();
}

// ---------- Ovoz ----------
function stopTalk() { $('teacher').classList.remove('talking'); setMood(curMood, true); }
function startTalk() { $('teacher').classList.add('talking'); $('moodTxt').textContent = LABEL.talking; $('moodTxt').className = ''; }
function stopSpeech() {
  if (audio) { audio.pause(); audio = null; }
  if ('speechSynthesis' in window) speechSynthesis.cancel();
  stopTalk();
}
function browserSay(text) {
  if (!('speechSynthesis' in window)) return;
  const u = new SpeechSynthesisUtterance(text);
  u.lang = 'uz-UZ'; u.rate = 0.95;
  u.onstart = startTalk; u.onend = stopTalk; u.onerror = stopTalk;
  speechSynthesis.speak(u);
}
async function say(text) {
  if (!speakOn || !text) return;
  stopSpeech();
  try {
    const r = await fetch('/api/tts', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text})});
    if (!r.ok) throw new Error('tts');
    const url = URL.createObjectURL(await r.blob());
    audio = new Audio(url);
    audio.onplay = startTalk;
    audio.onended = () => { stopTalk(); URL.revokeObjectURL(url); };
    audio.onerror = stopTalk;
    await audio.play();
  } catch (e) { browserSay(text); }
}
function setMood(m, quiet) {
  curMood = m;
  $('avatar').className = 'avatar ' + m;
  $('moodTxt').textContent = LABEL[m] || LABEL.neutral;
  $('moodTxt').className = (m === 'angry' || m === 'shout') ? 'red' : '';
  if (!quiet && (m === 'angry' || m === 'shout') && fx) {
    if (m === 'shout') { const f = $('flash'); f.classList.remove('go'); void f.offsetWidth; f.classList.add('go'); }
    beep(m === 'shout' ? 55 : 70, 0.5, 'square', 0.15);
  }
}

// ---------- Auth ----------
function openAuth() { show('authModal'); setTimeout(() => $('aU').focus(), 50); }
function setAuthMode(m) {
  authMode = m;
  $('tLogin').classList.toggle('on', m === 'login');
  $('tReg').classList.toggle('on', m === 'register');
  $('authBtn').textContent = m === 'login' ? 'Kirish' : "Ro'yxatdan o'tish";
  $('aP').autocomplete = m === 'login' ? 'current-password' : 'new-password';
  $('authErr').textContent = '';
}
async function submitAuth(e) {
  e.preventDefault();
  $('authErr').textContent = '';
  $('authBtn').disabled = true;
  try {
    const j = await api(authMode === 'login' ? '/api/login' : '/api/register', {username: $('aU').value.trim(), password: $('aP').value, ref: new URLSearchParams(location.search).get('ref') || ''});
    $('aP').value = '';
    hide('authModal');
    onLoggedIn(j.user);
    go('learn');
  } catch (err) {
    $('authErr').textContent = err.message === 'login' ? '' : err.message;
  } finally { $('authBtn').disabled = false; }
}
function onLoggedIn(u) {
  user = u;
  $('loginBtn').classList.add('hidden');
  $('logoutBtn').classList.remove('hidden');
  $('navAdmin').classList.toggle('hidden', !u.admin);
  $('bnAdmin').classList.toggle('hidden', !u.admin);
  if (!localStorage.getItem('hoppy_help')) { show('helpModal'); localStorage.setItem('hoppy_help', '1'); }
  lastUnread = 0; lastPaid = u.paid;
  clearInterval(pollT);
  pollT = setInterval(poll, 12000);
  poll();
}
function onLoggedOut() {
  user = null;
  clearInterval(pollT);
  stopSpeech();
  $('loginBtn').classList.remove('hidden');
  $('logoutBtn').classList.add('hidden');
  $('navAdmin').classList.add('hidden');
  $('bnAdmin').classList.add('hidden');
  ['bSup', 'bAdm', 'bSup2'].forEach(b => hide(b));
  go('home');
}
async function logout() {
  try { await api('/api/logout', {}); } catch (e) {}
  onLoggedOut();
}

// ---------- Bildirishnoma ----------
async function poll() {
  if (!user) return;
  try {
    const r = await fetch('/api/notify');
    const j = await r.json();
    const badge = j.admin ? $('bAdm') : $('bSup');
    badge.textContent = j.unread;
    badge.classList.toggle('hidden', !j.unread);
    $('bSup2').textContent = j.unread;
    $('bSup2').classList.toggle('hidden', !j.unread || j.admin);
    if (j.unread > lastUnread) {
      beep(880, 0.25, 'sine', 0.2);
      if (j.admin) toast('Yangi murojaat: ' + (j.who || ''));
      else toast('Administratordan yangi xabar');
      if (curView === 'support' && !j.admin) loadSupport();
      if (curView === 'admin' && j.admin) loadAdmin();
    }
    lastUnread = j.unread;
    if (lastPaid === false && j.paid) { toast("To'lov tasdiqlandi! Kursga to'liq kirish ochildi."); beep(660, 0.4, 'sine', 0.2); }
    lastPaid = j.paid;
    if (user) { user.paid = j.paid; applyLock(); }
  } catch (e) {}
}

// ---------- To'lov ----------
function openPay(limit) {
  $('payLead').textContent = limit
    ? "Chatga yozish uchun avval kursni to'lang."
    : "Kursga to'liq kirish uchun to'lov qiling.";
  $('payCard').textContent = cfg.card || "Rekvizitlar \"Murojaat\" bo'limida beriladi";
  $('payHolder').textContent = cfg.holder || '';
  show('payModal');
}

// ---------- Dars ----------
function applyLock() {
  const locked = !(user && user.paid);
  $('lockBox').classList.toggle('hidden', !locked);
  $('composer').classList.toggle('hidden', locked);
  $('quick').classList.toggle('hidden', locked);
}
async function refreshMe() {
  try { const j = await (await fetch('/api/me')).json(); if (j.user) { user = j.user; lastPaid = user.paid; } } catch (e) {}
  applyLock();
}
async function loadLearn() {
  await refreshMe();
  try { await Promise.all([loadModels(), loadCurriculum(), loadHistory(), loadStats()]); }
  catch (e) { if (!['login', 'paywall'].includes(e.message)) toast(e.message, true); }
}
async function loadCurriculum() {
  const j = await api('/api/curriculum');
  curr = j.modules;
  updateLessonBar();
  const box = $('curr');
  box.innerHTML = '';
  curr.forEach((m, i) => {
    const d = el('div', 'mod' + (m.key === mode ? ' on' : ''));
    const h = el('div', 'mh');
    h.append(el('div', 'mn', '0' + (i + 1)), el('div', 'mt', m.title), el('div', 'mp', m.done + '/' + m.lessons.length));
    h.onclick = () => { mode = m.key; localStorage.setItem('hoppy_mode', mode); stopSpeech(); loadCurriculum(); loadHistory(); };
    d.appendChild(h);
    if (m.key === mode) {
      const ls = el('div', 'ls');
      m.lessons.forEach((t, k) => {
        const r = el('div', k < m.done ? 'd' : (k === m.done ? 'c' : ''));
        r.append(el('span', '', k < m.done ? '✓' : (k === m.done ? '▶' : '○')), el('span', '', t));
        ls.appendChild(r);
      });
      d.appendChild(ls);
    }
    box.appendChild(d);
  });
}
function updateLessonBar() {
  const m = curr.find(x => x.key === mode);
  const bar = $('lessonBar');
  if (!m) return;
  bar.innerHTML = '';
  if (m.done >= m.lessons.length) {
    bar.append(el('b', '', m.title + ': '), document.createTextNode("bosqich tugadi! Dastur ro'yxatidan keyingi bosqichni tanlang."));
    return;
  }
  bar.append(el('b', '', m.title + ' · ' + (m.done + 1) + '/' + m.lessons.length + '-dars: '), document.createTextNode(m.lessons[m.done]));
}
function buildQuick() {
  const box = $('quick');
  box.innerHTML = '';
  [['Boshlaymiz', 'boshlaymiz'], ['Davom', 'davom'], ['Tushunmadim', 'Tushunmadim, yana oddiyroq va misol bilan tushuntir']].forEach(([a, b]) => {
    const x = el('button', 'sm', a); x.type = 'button';
    x.onclick = () => { $('inp').value = b; sendChat(); };
    box.appendChild(x);
  });
}
function addBubble(role, text, angry) {
  const d = el('div', 'msg ' + (role === 'user' ? 'user' : 'bot') + (angry ? ' angry' : ''), text);
  $('chat').appendChild(d);
  return d;
}
function scrollChat() { const c = $('chat'); c.scrollTop = c.scrollHeight; }
async function loadHistory() {
  const j = await api('/api/history?mode=' + encodeURIComponent(mode));
  $('chat').innerHTML = '';
  if (!j.messages.length) addBubble('bot', INTRO[mode]);
  j.messages.forEach(m => addBubble(m.role === 'user' ? 'user' : 'bot', m.content));
  scrollChat();
}
async function loadModels() {
  const sel = $('model');
  const j = await api('/api/models');
  sel.innerHTML = '';
  (j.models || []).forEach(m => sel.appendChild(new Option(m, m)));
  if (!sel.options.length) sel.appendChild(new Option(j.error || 'Model topilmadi', ''));
}
function parseTags(full) {
  const mood = (full.match(/\[mood:(\w+)\]/) || [])[1] || null;
  const next = /\[next\]/.test(full);
  const clean = full.replace(/\[(?:mood|score|next)[^\]]*\]/g, '').replace(/\[[a-z:]*$/, '').trim();
  return {mood, next, clean};
}
async function sendChat() {
  const inp = $('inp');
  const text = inp.value.trim();
  if (!text || busy) return;
  if (!(user && user.paid)) { openPay(true); return; }
  busy = true; $('send').disabled = true;
  stopSpeech();
  inp.value = '';
  const ub = addBubble('user', text);
  const bot = addBubble('bot', '...');
  scrollChat();
  setMood('neutral', true);
  let full = '', blocked = false;
  try {
    const r = await fetch('/api/chat', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: text, mode, model: $('model').value})
    });
    if (r.status === 401) { onLoggedOut(); openAuth(); throw new Error('login'); }
    if (r.status === 402) { blocked = true; throw new Error('paywall'); }
    if (!r.ok) { let j = {}; try { j = await r.json(); } catch (e) {} throw new Error(j.error || 'Xato yuz berdi'); }
    const gained = +(r.headers.get('X-Xp') || 0);
    if (gained) toast('+' + gained + ' XP');
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      full += dec.decode(value, {stream: true});
      bot.textContent = parseTags(full).clean;
      scrollChat();
    }
  } catch (err) {
    if (blocked) { ub.remove(); bot.remove(); inp.value = text; openPay(true); busy = false; $('send').disabled = false; return; }
    if (err.message !== 'login') full = '[mood:angry] Xato: ' + err.message;
  }
  const {mood, next, clean} = parseTags(full);
  bot.textContent = clean || '...';
  if (mood === 'angry' || mood === 'shout') bot.classList.add('angry');
  setMood(mood || 'neutral');
  say(clean);
  if (next) { toast("Dars o'tildi! +20 XP"); loadCurriculum().catch(() => {}); }
  busy = false; $('send').disabled = false;
  loadStats().catch(() => {});
  inp.focus();
}

// ---------- Statistika ----------
function lastDays(n) {
  const out = [];
  for (let i = n - 1; i >= 0; i--) { const d = new Date(); d.setDate(d.getDate() - i); out.push(d.toISOString().slice(0, 10)); }
  return out;
}
function bars(box, map, unit) {
  box.innerHTML = '';
  const max = Math.max(5, ...Object.values(map), 1);
  lastDays(7).forEach(d => {
    const c = el('div'), b = el('i');
    b.style.height = Math.max(4, (map[d] || 0) / max * 100) + '%';
    b.title = d + ': ' + (map[d] || 0) + ' ' + unit;
    c.append(el('span', '', String(map[d] || 0)), b, el('span', '', d.slice(5)));
    box.appendChild(c);
  });
}
async function loadStats() {
  const s = await api('/api/stats');
  $('lvl').textContent = s.level; $('xp').textContent = s.xp; $('streak').textContent = s.streak;
  const pct = Math.min(100, Math.round(s.today / s.goal * 100));
  $('goalFill').style.width = pct + '%';
  $('goalTxt').textContent = 'Bugun: ' + s.today + ' / ' + s.goal + ' faollik';
  $('goalIn').value = s.goal;
  return s;
}
async function loadProfile() {
  try {
    const s = await loadStats();
    $('pLvl').textContent = s.level; $('pStreak').textContent = s.streak;
    $('pLessons').textContent = s.lessons_done; $('pLessonsT').textContent = 'jami ' + s.lessons_total + ' ta darsdan';
    $('pMsgs').textContent = s.messages;
    bars($('pWeek'), Object.fromEntries(s.weekly.map(w => [w.day, w.xp])), 'XP');
    $('payState').textContent = user && user.paid ? "Kursga to'liq kirish: ochiq ✓" : "Hozir bepul sinov rejimidasiz. To'liq kirish uchun 150 000 so'm to'lang.";
  } catch (e) { if (!['login', 'paywall'].includes(e.message)) toast(e.message, true); }
}

// ---------- Murojaat ----------
function renderThread(box, msgs, meSender) {
  box.innerHTML = '';
  if (!msgs.length) box.appendChild(el('div', 'empty', 'Hali xabar yo\'q. Birinchi bo\'lib yozing.'));
  msgs.forEach(m => {
    const b = el('div', 'sb ' + (m.sender === meSender ? 'me' : 'other'));
    if (m.text) b.appendChild(el('div', '', m.text));
    if (m.has_img) {
      const im = el('img'); im.src = '/api/support/img/' + m.id; im.alt = 'chek';
      im.onclick = () => window.open(im.src, '_blank');
      b.appendChild(im);
    }
    b.appendChild(el('small', '', m.created.replace('T', ' ').slice(0, 16)));
    box.appendChild(b);
  });
  box.scrollTop = box.scrollHeight;
}
async function loadSupport() {
  try {
    const j = await api('/api/support');
    renderThread($('supThread'), j.messages, 'user');
    lastUnread = 0; hide('bSup'); hide('bSup2');
  } catch (e) { if (!['login', 'paywall'].includes(e.message)) toast(e.message, true); }
}
async function sendSupport(e) {
  e.preventDefault();
  const text = $('supText').value.trim(), f = $('supFile').files[0];
  if (!text && !f) return;
  const fd = new FormData();
  fd.append('text', text);
  if (f) fd.append('file', f);
  try {
    const r = await fetch('/api/support', {method: 'POST', body: fd});
    const j = await r.json().catch(() => ({}));
    if (r.status === 401) { onLoggedOut(); openAuth(); return; }
    if (!r.ok) throw new Error(j.error || 'Xato');
    $('supText').value = ''; $('supFile').value = ''; $('fileName').textContent = '';
    loadSupport();
  } catch (err) { toast(err.message, true); }
}

// ---------- Admin ----------
function kpi(k, v, s) {
  const d = el('div', 'card kpi');
  d.append(el('div', 'k', k), el('div', 'v', String(v)), el('div', 's', s || ''));
  return d;
}
async function loadAdmin() {
  const active = document.querySelector('[data-at].on').dataset.at;
  try {
    if (active === 'ov') await adminOverview();
    if (active === 'us') await adminUsers();
    if (active === 'su') await adminSupport();
  } catch (e) { if (!['login', 'paywall'].includes(e.message)) toast(e.message, true); }
}
async function adminOverview() {
  const o = await api('/api/admin/overview');
  const box = $('at-ov');
  box.innerHTML = '';
  const k = el('div', 'kpis');
  const okp = o.ai_total ? Math.round(o.ai_ok / o.ai_total * 100) : 0;
  k.append(
    kpi("Foydalanuvchilar", o.users, 'bugun yangi: ' + o.new_today),
    kpi("To'laganlar", o.paid, 'taxminiy tushum: ' + fmt(o.revenue) + " so'm"),
    kpi('Bugun faol', o.active_today, 'kirib dars qilganlar'),
    kpi('Murojaat (o\'qilmagan)', o.unread, 'javob kutayotgan xabarlar'),
    kpi('Xabarlar', o.msgs_total, 'bugun: ' + o.msgs_today),
    kpi("O'tilgan darslar", o.lessons_passed, 'hamma o\'quvchilar bo\'yicha'),
    kpi('AI so\'rovlari', o.ai_total, 'bugun: ' + o.ai_today),
    kpi('AI muvaffaqiyati', okp + '%', 'xato: ' + (o.ai_total - o.ai_ok)),
    kpi('AI javob tezligi', (o.ai_avg_ms / 1000).toFixed(1) + ' s', "o'rtacha, muvaffaqiyatli so'rovlar")
  );
  box.appendChild(k);
  const two = el('div', 'grid3'); two.style.marginTop = '16px';
  const c1 = el('div', 'card'); c1.append(el('div', 'mut', "AI so'rovlari (7 kun)")); const w1 = el('div', 'wk'); c1.appendChild(w1);
  const c2 = el('div', 'card'); c2.append(el('div', 'mut', "Yangi foydalanuvchilar (7 kun)")); const w2 = el('div', 'wk'); c2.appendChild(w2);
  two.append(c1, c2); box.appendChild(two);
  bars(w1, o.ai_days, "so'rov"); bars(w2, o.new_days, 'kishi');
  const c3 = el('div', 'card scrollx'); c3.style.marginTop = '16px';
  c3.appendChild(el('div', 'mut', 'AI modellar bo\'yicha'));
  const t = el('table');
  t.innerHTML = '<tr><th>Model</th><th>So\'rov</th><th>Muvaffaqiyatli</th><th>O\'rtacha, ms</th></tr>';
  if (!o.models.length) { const r = el('tr'); const td = el('td', '', "Hali ma'lumot yo'q"); td.colSpan = 4; r.appendChild(td); t.appendChild(r); }
  o.models.forEach(m => {
    const r = el('tr');
    [m.model, m.n, m.ok, m.ms].forEach(v => r.appendChild(el('td', '', String(v))));
    t.appendChild(r);
  });
  c3.appendChild(t); box.appendChild(c3);
  const b = $('bAdm'); b.textContent = o.unread; b.classList.toggle('hidden', !o.unread);
}
async function adminUsers() {
  const j = await api('/api/admin/users');
  const box = $('at-us');
  box.innerHTML = '';
  const inp = el('input'); inp.placeholder = 'Login bo\'yicha qidirish...'; inp.style.maxWidth = '320px'; inp.style.marginBottom = '14px';
  box.appendChild(inp);
  const wrap = el('div', 'card scrollx');
  const t = el('table');
  t.innerHTML = "<tr><th>Login</th><th>Ro'yxatdan</th><th>XP</th><th>Streak</th><th>Darslar</th><th>Xabar</th><th>Holat</th><th></th></tr>";
  const rows = [];
  j.users.forEach(u => {
    const r = el('tr');
    r.dataset.n = u.username.toLowerCase();
    r.append(el('td', '', u.username), el('td', '', u.created.slice(0, 10)), el('td', '', String(u.xp)), el('td', '', String(u.streak)), el('td', '', String(u.lessons)), el('td', '', String(u.msgs)));
    const st = el('td'); st.appendChild(el('span', 'tag ' + (u.paid ? 'ok' : 'no'), u.paid ? "To'lagan" : 'Bepul'));
    const ac = el('td'); ac.style.whiteSpace = 'nowrap';
    const pb = el('button', 'sm ' + (u.paid ? '' : 'gold'), u.paid ? 'Yopish' : 'Ochish');
    pb.onclick = async () => {
      if (u.paid && !confirm(u.username + ' uchun kirishni yopasizmi?')) return;
      try { await api('/api/admin/users/' + u.id + '/paid', {paid: !u.paid}); adminUsers(); toast(u.paid ? 'Yopildi' : 'Kurs ochildi'); }
      catch (e) { toast(e.message, true); }
    };
    const cb = el('button', 'sm', 'Suhbat'); cb.style.marginLeft = '6px'; cb.onclick = () => openChatModal(u);
    const mb = el('button', 'sm', u.unread ? 'Xabar (' + u.unread + ')' : 'Xabar'); mb.style.marginLeft = '6px';
    mb.onclick = () => { adminThread = u.id; switchAdminTab('su'); };
    ac.append(pb, cb, mb);
    r.append(st, ac);
    t.appendChild(r); rows.push(r);
  });
  if (!j.users.length) { const r = el('tr'); const td = el('td', '', "Hali foydalanuvchi yo'q"); td.colSpan = 8; r.appendChild(td); t.appendChild(r); }
  inp.oninput = () => rows.forEach(r => r.classList.toggle('hidden', !r.dataset.n.includes(inp.value.toLowerCase())));
  wrap.appendChild(t); box.appendChild(wrap);
}
async function openChatModal(u) {
  $('cmTitle').textContent = u.username + ' suhbatlari';
  const sel = $('cmMode'); sel.innerHTML = '';
  Object.keys(MODE_NAME).forEach(k => sel.appendChild(new Option(MODE_NAME[k], k)));
  const loadIt = async () => {
    try {
      const j = await api('/api/admin/chats/' + u.id + '?mode=' + sel.value);
      const b = $('cmBody'); b.innerHTML = '';
      if (!j.messages.length) b.appendChild(el('div', 'empty', 'Suhbat yo\'q'));
      j.messages.forEach(m => {
        const d = el('div', 'sb ' + (m.role === 'user' ? 'me' : 'other'));
        d.append(el('div', '', m.content), el('small', '', m.created.replace('T', ' ').slice(0, 16)));
        b.appendChild(d);
      });
      b.scrollTop = b.scrollHeight;
    } catch (e) { toast(e.message, true); }
  };
  sel.onchange = loadIt;
  show('chatModal'); loadIt();
}
async function adminSupport() {
  const j = await api('/api/admin/support');
  const box = $('at-su');
  box.innerHTML = '';
  const two = el('div', 'two');
  const list = el('div', 'tl'), pane = el('div');
  if (!j.threads.length) list.appendChild(el('div', 'empty', "Hali murojaat yo'q"));
  j.threads.forEach(t => {
    const d = el('div', 'ti' + (t.id === adminThread ? ' on' : ''));
    const b = el('b'); b.append(el('span', '', t.username));
    if (t.unread) b.appendChild(el('span', 'badge', String(t.unread)));
    if (t.unread) b.lastChild.style.position = 'static';
    d.append(b, el('span', '', t.last_text || '📎 chek'));
    d.onclick = () => { adminThread = t.id; adminSupport(); };
    list.appendChild(d);
  });
  two.append(list, pane); box.appendChild(two);
  if (adminThread) {
    const m = await api('/api/admin/support/' + adminThread);
    const head = el('div', 'row'); head.style.marginBottom = '10px';
    head.append(el('b', '', m.username), el('span', 'tag ' + (m.paid ? 'ok' : 'no'), m.paid ? "To'lagan" : 'Bepul'));
    const pb = el('button', 'sm ' + (m.paid ? '' : 'gold'), m.paid ? 'Kirishni yopish' : "To'lovni tasdiqlash (kursni ochish)");
    pb.onclick = async () => {
      try { await api('/api/admin/users/' + adminThread + '/paid', {paid: !m.paid}); toast(m.paid ? 'Yopildi' : 'Kurs ochildi'); adminSupport(); }
      catch (e) { toast(e.message, true); }
    };
    head.appendChild(pb);
    const th = el('div', 'thread'); th.style.height = '400px';
    renderThread(th, m.messages, 'admin');
    const f = el('form', 'row'); f.style.cssText = 'flex-wrap:nowrap;margin-top:10px';
    const ti = el('input'); ti.placeholder = 'Javob yozing...'; ti.maxLength = 1500;
    const sb = el('button', 'gold', 'Yuborish'); sb.type = 'submit';
    f.append(ti, sb);
    f.onsubmit = async e => {
      e.preventDefault();
      if (!ti.value.trim()) return;
      try { await api('/api/admin/support/' + adminThread, {text: ti.value}); adminSupport(); }
      catch (err) { toast(err.message, true); }
    };
    pane.append(head, th, f);
    poll();
  } else {
    pane.appendChild(el('div', 'empty', "Chapdan murojaatni tanlang"));
  }
}
function switchAdminTab(t) {
  document.querySelectorAll('[data-at]').forEach(b => b.classList.toggle('on', b.dataset.at === t));
  ['ov', 'us', 'su'].forEach(x => $('at-' + x).classList.toggle('hidden', x !== t));
  loadAdmin();
}

// ---------- Mikrofon ----------
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
let rec = null, recording = false;
if (SR) {
  rec = new SR(); rec.lang = 'uz-UZ'; rec.interimResults = false;
  rec.onresult = e => { $('inp').value = e.results[0][0].transcript; sendChat(); };
  rec.onend = () => { recording = false; $('mic').classList.remove('rec'); };
}

// ---------- Ultra markaz UI ----------
let ultraExam = null;
async function loadUltraHub(){
 try{
  const [b,c,p,po,r,l]=await Promise.all(['/api/ultra/leaderboard','/api/ultra/challenge','/api/ultra/prompts','/api/ultra/portfolio','/api/ultra/referral','/api/ultra/live'].map(x=>api(x)));
  $('ulRank').textContent='#'+b.rank;
  $('ulBoard').innerHTML=b.items.map((x,i)=>`<div style="display:flex;justify-content:space-between;padding:5px 0;border-bottom:1px solid var(--line)"><span>${i+1}. ${escapeHtml(x.username)}</span><b>${x.xp} XP</b></div>`).join('');
  $('chTitle').textContent=c.title; $('chTask').textContent=c.task; $('chState').textContent=c.completed?'Bugungi vazifa bajarilgan ✓':'Bugungi vazifa hali bajarilmagan'; $('chSubmit').disabled=c.completed;
  renderPrompts(p.items); renderPortfolio(po.items);
  $('refCode').textContent=r.code; $('refCount').textContent=`Taklif qilinganlar: ${r.invited} · Mukofot: ${r.reward_xp} XP`;
  $('liveList').innerHTML=l.items.length?l.items.map(x=>`<div style="padding:8px 0;border-bottom:1px solid var(--line)"><b>${escapeHtml(x.title)}</b><div>${escapeHtml(x.starts_at)}</div><p>${escapeHtml(x.description||'')}</p>${x.meeting_url?`<a href="${safeUrl(x.meeting_url)}" target="_blank" rel="noopener">Darsga kirish</a>`:''}</div>`).join(''):'Hozircha jonli dars belgilanmagan.';
 }catch(e){toast(e.message,true)}
}
function escapeHtml(x){return String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function safeUrl(x){try{const u=new URL(x);return u.protocol==='https:'?u.href:'#'}catch(e){return '#'}}
function renderPrompts(items){$('prList').innerHTML=items.length?items.map(x=>`<div style="border-top:1px solid var(--line);padding:8px 0"><b>${escapeHtml(x.title)}</b> <small>${escapeHtml(x.category)}</small><p style="white-space:pre-wrap">${escapeHtml(x.body)}</p><button class="sm" onclick="deleteUltraItem('prompts',${x.id})">O'chirish</button></div>`).join(''):'<p class="mut">Saqlangan prompt yo‘q.</p>'}
function renderPortfolio(items){$('poList').innerHTML=items.length?items.map(x=>`<div style="border-top:1px solid var(--line);padding:8px 0"><b>${escapeHtml(x.title)}</b><p>${escapeHtml(x.description)}</p>${x.url?`<a href="${safeUrl(x.url)}" target="_blank" rel="noopener">Loyihani ochish</a>`:''}<p class="mut">${escapeHtml(x.tags)}</p><button class="sm" onclick="deleteUltraItem('portfolio',${x.id})">O'chirish</button></div>`).join(''):"<p class='mut'>Portfolio hozircha bo'sh.</p>"}
window.deleteUltraItem=async function(kind,id){try{await api(`/api/ultra/${kind}/${id}`,null,'DELETE');loadUltraHub();toast("O'chirildi")}catch(e){toast(e.message,true)}};
async function startUltraExam(){const key=$('examPick').value;const data=await api('/api/ultra/exams');const exam=data.exams.find(x=>x.key===key);if(!exam)return;ultraExam={key,qs:exam.questions};$('examArea').innerHTML=exam.questions.map((q,i)=>`<div style="padding:8px 0;border-top:1px solid var(--line)"><b>${i+1}. ${escapeHtml(q.question)}</b>${q.options.map((a,j)=>`<label style="display:block;text-transform:none;letter-spacing:0;color:var(--txt);margin:6px 0"><input type="radio" name="uq${i}" value="${j}" style="width:auto"> ${escapeHtml(a)}</label>`).join('')}</div>`).join('');$('examStart').classList.add('hidden');$('examSubmit').classList.remove('hidden');$('examResult').textContent='';}
async function submitUltraExam(){if(!ultraExam)return;const answers=ultraExam.qs.map((q,i)=>{const x=document.querySelector(`input[name="uq${i}"]:checked`);return x?+x.value:-1});if(answers.includes(-1)){toast('Barcha savollarga javob bering',true);return}try{const r=await api('/api/ultra/exams/'+ultraExam.key,{answers});$('examResult').textContent=`Natija: ${r.score}/${r.total}. ${r.passed?'Imtihondan o‘tdingiz! +40 XP':'Yana tayyorlanib qayta urinib ko‘ring.'}`;$('examSubmit').classList.add('hidden');$('examStart').classList.remove('hidden');ultraExam=null;loadUltraHub()}catch(e){toast(e.message,true)}}
function bindUltra(){
 $('chSubmit').onclick=async()=>{try{await api('/api/ultra/challenge',{answer:$('chAnswer').value});toast('Challenge bajarildi: +15 XP');loadUltraHub()}catch(e){toast(e.message,true)}};
 $('examStart').onclick=()=>startUltraExam().catch(e=>toast(e.message,true));$('examSubmit').onclick=()=>submitUltraExam();
 $('prSave').onclick=async()=>{try{await api('/api/ultra/prompts',{title:$('prTitle').value,category:$('prCat').value,body:$('prBody').value});$('prTitle').value=$('prCat').value=$('prBody').value='';toast('Prompt saqlandi');loadUltraHub()}catch(e){toast(e.message,true)}};
 $('poSave').onclick=async()=>{try{await api('/api/ultra/portfolio',{title:$('poTitle').value,description:$('poDesc').value,url:$('poUrl').value,tags:$('poTags').value});$('poTitle').value=$('poDesc').value=$('poUrl').value=$('poTags').value='';toast('Loyiha qo‘shildi');loadUltraHub()}catch(e){toast(e.message,true)}};
 $('mentorAsk').onclick=async()=>{try{const r=await api('/api/ultra/mentor',{question:$('mentorQ').value});$('mentorA').textContent=r.answer}catch(e){toast(e.message,true)}};
 $('certBtn').onclick=async()=>{try{const c=await api('/api/ultra/certificate');$('certState').textContent=c.eligible?`${c.course}\n${c.username}\nKod: ${c.code}\nSana: ${c.issued}`:`Hali tayyor emas: ${c.completed}/${c.total} dars yakunlangan.`}catch(e){toast(e.message,true)}};
 $('refCopy').onclick=()=>{const link=location.origin+'/?ref='+encodeURIComponent($('refCode').textContent);navigator.clipboard?.writeText(link).then(()=>toast('Taklif havolasi nusxalandi')).catch(()=>toast(link));};
}

// ---------- Ulash ----------
function bindUI() {
 bindUltra();
  document.querySelectorAll('[data-go]').forEach(b => b.addEventListener('click', () => go(b.dataset.go)));
  document.querySelectorAll('[data-close]').forEach(b => b.onclick = () => hide(b.dataset.close));
  document.querySelectorAll('.modal').forEach(m => m.addEventListener('mousedown', e => { if (e.target === m) m.classList.add('hidden'); }));
  document.querySelectorAll('[data-at]').forEach(b => b.onclick = () => switchAdminTab(b.dataset.at));
  $('loginBtn').onclick = () => { setAuthMode('login'); openAuth(); };
  $('logoutBtn').onclick = logout;
  $('tLogin').onclick = () => setAuthMode('login');
  $('tReg').onclick = () => setAuthMode('register');
  $('authForm').addEventListener('submit', submitAuth);
  $('menuBtn').onclick = () => $('links').classList.toggle('open');
  ['payHero', 'payBtn', 'payInfo'].forEach(i => $(i).onclick = () => openPay(false));
  $('goSupport').onclick = () => { hide('payModal'); go('support'); };
  $('paidMsg').onclick = () => { $('supText').value = "Salom! 150 000 so'mni to'ladim. Chek rasmini yuboryapman."; $('supText').focus(); };
  $('lockPay').onclick = () => openPay(false);
  $('lockSup').onclick = () => go('support');
  $('helpBtn').onclick = () => show('helpModal');
  $('buyMsg').onclick = () => { $('supText').value = "Salom! Kursni sotib olmoqchiman."; $('supText').focus(); };
  $('supForm').addEventListener('submit', sendSupport);
  $('supFile').onchange = () => { const f = $('supFile').files[0]; $('fileName').textContent = f ? 'Tanlandi: ' + f.name : ''; };
  $('composer').addEventListener('submit', e => { e.preventDefault(); sendChat(); });
  $('inp').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChat(); } });
  $('mic').onclick = () => {
    if (!rec) { toast("Bu brauzerda mikrofon yo'q. Chrome ishlating.", true); return; }
    if (recording) { rec.stop(); return; }
    recording = true; $('mic').classList.add('rec'); rec.start();
  };
  $('clearChat').onclick = () => { $('chat').innerHTML = ''; addBubble('bot', INTRO[mode]); };
  $('saveSettings').onclick = async () => {
    try { await api('/api/settings', {goal: +$('goalIn').value}); toast('Saqlandi'); loadStats(); }
    catch (err) { toast(err.message, true); }
  };
  $('speakBtn').onclick = () => {
    speakOn = !speakOn; localStorage.setItem('hoppy_speak', speakOn ? '1' : '0');
    if (!speakOn) stopSpeech();
    $('speakBtn').textContent = speakOn ? 'Ovoz: yoqilgan' : "Ovoz: o'chirilgan";
  };
  $('fxBtn').onclick = () => {
    fx = !fx; localStorage.setItem('hoppy_fx', fx ? '1' : '0');
    $('fxBtn').textContent = fx ? 'Effekt: yoqilgan' : "Effekt: o'chirilgan";
  };
  $('speakBtn').textContent = speakOn ? 'Ovoz: yoqilgan' : "Ovoz: o'chirilgan";
  $('fxBtn').textContent = fx ? 'Effekt: yoqilgan' : "Effekt: o'chirilgan";
}

function buildRoadmap() {
  const items = [
    ['AI bilan ishlash', "AI nima, nimaga qodir, nimaga yo'q va u bilan to'g'ri muloqot."],
    ['Prompt yozish', "Rol, kontekst, talab, format, misol: to'liq prompt yozish."],
    ['Video prompt', "Kamera, yorug'lik, harakat, uslub: professional video prompt."],
    ['Flow bilan video', "Matn va rasmdan video, sahnalarni ulash, yakuniy loyiha."],
    ['Arena', "Modellarni bir xil prompt bilan solishtirish va eng yaxshisini tanlash."]
  ];
  const box = $('roadmap');
  items.forEach((it, i) => {
    const c = el('div', 'card');
    c.append(el('div', 'n', '0' + (i + 1)), el('h3', '', it[0]), el('p', '', it[1]));
    box.appendChild(c);
  });
}

async function init() {
  bindUI(); buildRoadmap(); buildQuick(); setAuthMode('login');
  try { cfg = await (await fetch('/api/config')).json(); $('cfgLessons').textContent = cfg.lessons; } catch (e) {}
  try {
    const r = await fetch('/api/me');
    const j = await r.json();
    if (j.user) onLoggedIn(j.user);
  } catch (e) {}
}
init();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
