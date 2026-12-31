"""Roman Urdu written in Urdu script, for a Pakistani Urdu voice (Azure ur-PK-Asad/Uzma).

Those voices read Urdu script; given Roman Urdu they read the letters as English ("Kya aap"
becomes noise). Known words come from a word list (the common words of a sales call, spelt
as in Urdu: "qeemat" -> "قیمت", "waqt" -> "وقت"); other clearly-Urdu words are written
letter by letter; every other word stays in Latin letters: product names, "budget", "test
drive", which the voice says in English, as Pakistanis do. Digits stay digits (read in Urdu).

Only the spoken form changes: transcripts and the screen keep the Roman Urdu text.
"""

from __future__ import annotations

import re

from app.sales.language import _MARKERS, _ONE_SPELLING

WORDS: dict[str, str] = {
    # greetings, politeness, people
    "assalam": "السلام", "assalamu": "السلام", "alaikum": "علیکم", "o": "و", "walaikum": "وعلیکم", "salam": "سلام",
    "khuda": "خدا", "hafiz": "حافظ", "allah": "اللہ", "inshallah": "ان شاء اللہ", "mashallah": "ماشاء اللہ",
    "shukriya": "شکریہ", "meharbani": "مہربانی", "maaf": "معاف", "maafi": "معافی", "kijiye": "کیجیے",
    "kijiyega": "کیجیے گا", "ji": "جی", "jee": "جی", "janab": "جناب", "sahab": "صاحب", "sahib": "صاحب",
    "sahiba": "صاحبہ", "begum": "بیگم", "bhai": "بھائی", "baji": "باجی", "aadab": "آداب",
    # pronouns
    "main": "میں", "mein": "میں", "hum": "ہم", "ham": "ہم", "aap": "آپ", "ap": "آپ", "tum": "تم", "mujhe": "مجھے",
    "mujh": "مجھ", "humein": "ہمیں", "hamein": "ہمیں", "aapko": "آپ کو", "aapka": "آپ کا", "aapki": "آپ کی",
    "aapke": "آپ کے", "mera": "میرا", "meri": "میری", "mere": "میرے", "hamara": "ہمارا", "hamari": "ہماری",
    "hamare": "ہمارے", "yeh": "یہ", "ye": "یہ", "woh": "وہ", "wo": "وہ", "is": "اس", "us": "اس", "in": "ان",
    "un": "ان", "inhein": "انہیں", "unhein": "انہیں", "apna": "اپنا", "apni": "اپنی", "apne": "اپنے", "kis": "کس",
    "jis": "جس", "sab": "سب", "koi": "کوئی", "kuch": "کچھ", "kisi": "کسی",
    # little words
    "ne": "نے", "ka": "کا", "ki": "کی", "ke": "کے", "ko": "کو", "se": "سے", "par": "پر", "pe": "پہ", "tak": "تک", "aur": "اور",
    "ya": "یا", "bhi": "بھی", "hi": "ہی", "to": "تو", "toh": "تو", "na": "نا", "nahi": "نہیں", "nahin": "نہیں",
    "mat": "مت", "haan": "ہاں", "han": "ہاں", "jo": "جو", "agar": "اگر", "lekin": "لیکن", "magar": "مگر",
    "phir": "پھر", "ab": "اب", "abhi": "ابھی", "kab": "کب", "jab": "جب", "kya": "کیا", "kyun": "کیوں",
    "kyunke": "کیونکہ", "kaise": "کیسے", "kaisa": "کیسا", "kaisi": "کیسی", "kaun": "کون", "konsa": "کونسا",
    "konsi": "کونسی", "kahan": "کہاں", "yahan": "یہاں", "wahan": "وہاں", "kitna": "کتنا", "kitni": "کتنی",
    "kitne": "کتنے", "itna": "اتنا", "itni": "اتنی", "itne": "اتنے", "sirf": "صرف", "bas": "بس", "zara": "ذرا",
    "bilkul": "بالکل", "zaroor": "ضرور", "shayad": "شاید", "ek": "ایک", "do": "دو", "teen": "تین", "chaar": "چار",
    "char": "چار", "paanch": "پانچ", "dono": "دونوں", "sath": "ساتھ", "saath": "ساتھ", "liye": "لیے",
    "baare": "بارے", "silsile": "سلسلے", "wala": "والا", "wali": "والی", "wale": "والے", "walay": "والے",
    "jaisa": "جیسا", "jaisi": "جیسی", "jaise": "جیسے", "taake": "تاکہ", "balke": "بلکہ", "pehle": "پہلے",
    "baad": "بعد", "andar": "اندر", "bahar": "باہر", "upar": "اوپر", "yahi": "یہی", "wohi": "وہی", "wahi": "وہی",
    "khud": "خود", "seedha": "سیدھا",
    # verbs
    "hai": "ہے", "hain": "ہیں", "hoon": "ہوں", "ho": "ہو", "tha": "تھا", "thi": "تھی", "the": "تھے", "thay": "تھے",
    "hoga": "ہوگا", "hogi": "ہوگی", "honge": "ہوں گے", "hota": "ہوتا", "hoti": "ہوتی", "hote": "ہوتے",
    "raha": "رہا", "rahi": "رہی", "rahe": "رہے", "karna": "کرنا", "karne": "کرنے", "karni": "کرنی", "karo": "کرو",
    "karein": "کریں", "karen": "کریں", "kar": "کر", "karta": "کرتا", "karti": "کرتی", "karte": "کرتے",
    "karunga": "کروں گا", "karungi": "کروں گی", "karenge": "کریں گے", "karegi": "کرے گی", "karega": "کرے گا",
    "kiya": "کیا", "kiye": "کیے", "karwa": "کروا", "karwao": "کرواؤ", "karwana": "کروانا", "sakta": "سکتا",
    "sakti": "سکتی", "sakte": "سکتے", "sakein": "سکیں", "chahiye": "چاہیے", "chahta": "چاہتا", "chahti": "چاہتی",
    "chahte": "چاہتے", "chahein": "چاہیں", "chahenge": "چاہیں گے", "bataun": "بتاؤں", "batao": "بتاؤ",
    "bataiye": "بتائیے", "batayein": "بتائیں", "bataen": "بتائیں", "bata": "بتا", "batana": "بتانا",
    "batata": "بتاتا", "batati": "بتاتی", "batate": "بتاتے", "dijiye": "دیجیے", "bol": "بول", "boliye": "بولیے",
    "bolo": "بولو", "dekh": "دیکھ", "dekhna": "دیکھنا", "dekhne": "دیکھنے", "dekhta": "دیکھتا", "dekhte": "دیکھتے",
    "dekhiye": "دیکھیے", "dekhein": "دیکھیں", "aa": "آ", "aana": "آنا", "aane": "آنے", "aaiye": "آئیے",
    "aayein": "آئیں", "aaenge": "آئیں گے", "aayenge": "آئیں گے", "aata": "آتا", "aati": "آتی", "aate": "آتے",
    "aaya": "آیا", "aayi": "آئی", "ja": "جا", "jana": "جانا", "jaane": "جانے", "jaata": "جاتا", "jaati": "جاتی",
    "jaate": "جاتے", "jayega": "جائے گا", "jayegi": "جائے گی", "jayenge": "جائیں گے", "gaya": "گیا", "gayi": "گئی",
    "gaye": "گئے", "de": "دے", "dena": "دینا", "dein": "دیں", "deta": "دیتا", "deti": "دیتی", "dete": "دیتے",
    "dunga": "دوں گا", "doonga": "دوں گا", "denge": "دیں گے", "diya": "دیا", "le": "لے", "lena": "لینا", "lein": "لیں",
    "leta": "لیتا", "leti": "لیتی", "lete": "لیتے", "lunga": "لوں گا", "lenge": "لیں گے", "liya": "لیا",
    "loon": "لوں", "doon": "دوں", "mil": "مل", "milna": "ملنا", "milega": "ملے گا", "milegi": "ملے گی",
    "milenge": "ملیں گے", "milta": "ملتا", "milti": "ملتی", "milte": "ملتے", "samajh": "سمجھ",
    "samajhta": "سمجھتا", "samajhti": "سمجھتی", "samajhte": "سمجھتے", "samjha": "سمجھا", "soch": "سوچ",
    "sochna": "سوچنا", "sochte": "سوچتے", "sun": "سن", "suniye": "سنیے", "sunein": "سنیں", "lagta": "لگتا",
    "lagti": "لگتی", "lagte": "لگتے", "lag": "لگ", "rakh": "رکھ", "rakhein": "رکھیں", "rakhte": "رکھتے",
    "chal": "چل", "chalti": "چلتی", "chalta": "چلتا", "chalte": "چلتے", "chalo": "چلو", "chalega": "چلے گا",
    "pata": "پتا", "guzre": "گزرے", "khareedna": "خریدنا", "khareed": "خرید", "khareedne": "خریدنے",
    "bhej": "بھیج", "bhejta": "بھیجتا", "bhejenge": "بھیجیں گے", "bhejwa": "بھجوا", "bhijwa": "بھجوا",
    "intezar": "انتظار", "pasand": "پسند", "farmaiye": "فرمائیے", "hata": "ہٹا", "poocha": "پوچھا",
    "poochna": "پوچھنا", "poochne": "پوچھنے", "haal": "حال", "humse": "ہم سے", "aapse": "آپ سے",
    "laiye": "لائیے", "tashreef": "تشریف", "khidmat": "خدمت", "hazir": "حاضر", "arz": "عرض",
    # sales words
    "gaari": "گاڑی", "gaariyan": "گاڑیاں", "gaariyon": "گاڑیوں", "qeemat": "قیمت", "paise": "پیسے",
    "rupay": "روپے", "rs": "روپے", "lakh": "لاکھ", "crore": "کروڑ", "hazar": "ہزار", "sau": "سو", "qist": "قسط",
    "qiston": "قسطوں", "mehnga": "مہنگا", "mehngi": "مہنگی", "mehnge": "مہنگے", "sasta": "سستا", "sasti": "سستی",
    "saste": "سستے", "kam": "کم", "zyada": "زیادہ", "behtar": "بہتر", "acha": "اچھا", "achi": "اچھی",
    "ache": "اچھے", "bura": "برا", "naya": "نیا", "nayi": "نئی", "naye": "نئے", "purana": "پرانا", "bara": "بڑا",
    "bari": "بڑی", "bare": "بڑے", "chhota": "چھوٹا", "chhoti": "چھوٹی", "chhote": "چھوٹے", "bohat": "بہت",
    "thora": "تھوڑا", "thori": "تھوڑی", "thore": "تھوڑے", "zaroorat": "ضرورت", "zaroori": "ضروری",
    "tafseel": "تفصیل", "maloomat": "معلومات", "maloom": "معلوم", "mazeed": "مزید", "faida": "فائدہ",
    "fayda": "فائدہ", "khaas": "خاص", "khasiyat": "خصوصیت", "masla": "مسئلہ", "mushkil": "مشکل", "aasan": "آسان",
    "theek": "ٹھیک", "sahi": "صحیح", "ghalat": "غلط", "pakka": "پکا", "dastyab": "دستیاب", "maujood": "موجود",
    "khatam": "ختم", "dukaan": "دکان", "daftar": "دفتر", "dafter": "دفتر", "shahar": "شہر", "ghar": "گھر",
    "khandan": "خاندان", "bachon": "بچوں", "bache": "بچے", "bachay": "بچے", "log": "لوگ", "logon": "لوگوں",
    "insaan": "انسان", "banda": "بندہ", "sawal": "سوال", "jawab": "جواب", "masroof": "مصروف", "fursat": "فرصت",
    "mauqa": "موقع", "faisla": "فیصلہ", "mashwara": "مشورہ", "baat": "بات", "baatein": "باتیں", "kaam": "کام",
    "cheez": "چیز", "rang": "رنگ", "safar": "سفر", "tel": "تیل", "intikhab": "انتخاب", "ummeed": "امید",
    "yaqeen": "یقین", "fikar": "فکر", "fikr": "فکر", "awaaz": "آواز", "saaf": "صاف", "dobara": "دوبارہ",
    "salah": "صلاح", "sahulat": "سہولت", "rabta": "رابطہ", "tareeqa": "طریقہ", "munasib": "مناسب",
    "lamha": "لمحہ", "paas": "پاس", "pas": "پاس", "sukoon": "سکون", "dilchaspi": "دلچسپی", "zikr": "ذکر",
    "pichli": "پچھلی", "dafa": "دفعہ", "mukhtasar": "مختصر", "record": "ریکارڈ", "calls": "کالز", "call": "کال",
    "phone": "فون", "number": "نمبر", "team": "ٹیم",
    # time
    "aaj": "آج", "kal": "کل", "parson": "پرسوں", "subah": "صبح", "dopehar": "دوپہر", "shaam": "شام", "raat": "رات",
    "baje": "بجے", "sadhe": "ساڑھے", "sawa": "سوا", "paune": "پونے", "dedh": "ڈیڑھ", "dhai": "ڈھائی", "peer": "پیر",
    "pir": "پیر", "mangal": "منگل", "budh": "بدھ", "jumerat": "جمعرات", "juma": "جمعہ", "hafta": "ہفتہ",
    "hafte": "ہفتے", "itwaar": "اتوار", "din": "دن", "waqt": "وقت", "mahina": "مہینہ", "mahine": "مہینے",
    "saal": "سال", "jaldi": "جلدی", "der": "دیر", "fauran": "فوراً", "aainda": "آئندہ", "baqi": "باقی",
    "second": "سیکنڈ", "minute": "منٹ",
    # numbers as words ("pachees lakh"): left in Latin letters the voice reads them as English
    "chhe": "چھ", "chay": "چھ", "saat": "سات", "aath": "آٹھ", "nau": "نو", "das": "دس", "gyarah": "گیارہ",
    "barah": "بارہ", "terah": "تیرہ", "chaudah": "چودہ", "pandrah": "پندرہ", "solah": "سولہ", "satrah": "سترہ",
    "atharah": "اٹھارہ", "unnees": "انیس", "bees": "بیس", "ikkees": "اکیس", "bais": "بائیس", "baees": "بائیس",
    "teis": "تئیس", "chaubees": "چوبیس", "pachees": "پچیس", "pachis": "پچیس", "chhabbees": "چھبیس",
    "sattais": "ستائیس", "athais": "اٹھائیس", "untees": "انتیس", "tees": "تیس", "paintees": "پینتیس",
    "chalees": "چالیس", "chalis": "چالیس", "paintalees": "پینتالیس", "pachaas": "پچاس", "pachas": "پچاس",
    "pachpan": "پچپن", "painsath": "پینسٹھ", "sattar": "ستر", "pachattar": "پچھتر",
    "assi": "اسی", "pachasi": "پچاسی", "nabbe": "نوے", "nawway": "نوے", "pichanway": "پچانوے",
    # everyday words of a sales call
    "aaram": "آرام", "araam": "آرام", "baith": "بیٹھ", "baithe": "بیٹھے", "baithein": "بیٹھیں", "ahem": "اہم",
    "achha": "اچھا", "achhi": "اچھی", "achhe": "اچھے", "accha": "اچھا", "acchi": "اچھی", "ghanta": "گھنٹہ",
    "ghante": "گھنٹے", "haftay": "ہفتے", "zindagi": "زندگی", "pareshani": "پریشانی", "pareshan": "پریشان",
    "hisaab": "حساب", "hisab": "حساب", "kharcha": "خرچہ", "kharch": "خرچ", "bachat": "بچت", "mehfooz": "محفوظ",
    "majboot": "مضبوط", "mazboot": "مضبوط", "khoobsurat": "خوبصورت", "pasandeeda": "پسندیدہ", "mashhoor": "مشہور",
    "asaan": "آسان", "fori": "فوری", "seedhi": "سیدھی", "taiyar": "تیار", "tayyar": "تیار", "mukammal": "مکمل",
    "waise": "ویسے", "zaahir": "ظاہر", "shuru": "شروع", "aakhri": "آخری", "pehla": "پہلا",
    "pehli": "پہلی", "doosra": "دوسرا", "doosri": "دوسری", "teesra": "تیسرا", "sochiye": "سوچیے", "chaliye": "چلیے",
    "milkar": "مل کر", "milke": "مل کے", "kehna": "کہنا", "kehte": "کہتے",
    "kaha": "کہا", "keh": "کہ", "boli": "بولی", "suna": "سنا", "dekha": "دیکھا",
    "hissa": "حصہ", "hisse": "حصے", "kiraya": "کرایہ", "taraf": "طرف", "jagah": "جگہ", "sheher": "شہر",
    "raasta": "راستہ", "pani": "پانی", "dil": "دل", "khushi": "خوشی", "khush": "خوش",
    "dost": "دوست", "walid": "والد", "walida": "والدہ", "biwi": "بیوی", "shohar": "شوہر", "beta": "بیٹا",
    "beti": "بیٹی", "abbu": "ابو", "ammi": "امی",
    "madad": "مدد", "maine": "میں نے", "lega": "لے گا", "darkhwast": "درخواست", "kaunsa": "کونسا",
    "rahega": "رہے گا", "rahegi": "رہے گی", "sunai": "سنائی", "ijazat": "اجازت", "aasaan": "آسان", "kare": "کرے",
    "di": "دی", "lagega": "لگے گا", "lagegi": "لگے گی", "guzar": "گزر", "chuka": "چکا", "chuki": "چکی",
    "chuke": "چکے", "qareeb": "قریب", "poora": "پورا", "poori": "پوری", "saka": "سکا", "saki": "سکی", "li": "لی",
    "karke": "کر کے", "tay": "طے", "isay": "اسے", "ise": "اسے", "usay": "اسے", "humne": "ہم نے", "aapne": "آپ نے",
}
# Common Pakistani names, spelt as in Urdu: in Latin letters the voice says them like English
# ("Ali" came out wrong). Used in both modes: a name in Urdu script is right for every Urdu voice.
NAMES: dict[str, str] = {
    "ali": "علی", "ahmed": "احمد", "ahmad": "احمد", "muhammad": "محمد", "mohammad": "محمد", "hassan": "حسن",
    "hasan": "حسن", "hussain": "حسین", "husain": "حسین", "raza": "رضا", "usman": "عثمان", "umar": "عمر",
    "omar": "عمر", "bilal": "بلال", "imran": "عمران", "kamran": "کامران", "faisal": "فیصل", "asad": "اسد",
    "zain": "زین", "hamza": "حمزہ", "saad": "سعد", "fahad": "فہد", "tariq": "طارق", "khalid": "خالد",
    "shahbaz": "شہباز", "shahzad": "شہزاد", "waqas": "وقاص", "danish": "دانش", "adnan": "عدنان", "arslan": "ارسلان",
    "junaid": "جنید", "salman": "سلمان", "nadeem": "ندیم", "naveed": "نوید", "javed": "جاوید", "aslam": "اسلم",
    "akram": "اکرم", "rashid": "راشد", "sajid": "ساجد", "zahid": "زاہد", "abdullah": "عبداللہ", "ayaan": "ایان",
    "ibrahim": "ابراہیم", "yousuf": "یوسف", "yusuf": "یوسف", "haider": "حیدر", "abbas": "عباس", "farhan": "فرحان",
    "khan": "خان", "malik": "ملک", "butt": "بٹ", "chaudhry": "چوہدری", "qureshi": "قریشی", "sheikh": "شیخ",
    "siddiqui": "صدیقی", "awan": "اعوان", "mirza": "مرزا", "baig": "بیگ", "shah": "شاہ", "rana": "رانا",
    "fatima": "فاطمہ", "ayesha": "عائشہ", "aisha": "عائشہ", "zainab": "زینب", "maryam": "مریم", "mariam": "مریم",
    "sana": "ثنا", "hina": "حنا", "amna": "آمنہ", "sara": "سارہ", "sarah": "سارہ", "mahnoor": "ماہ نور",
    "noor": "نور", "iqra": "اقرا", "rabia": "رابعہ", "nadia": "نادیہ", "saima": "صائمہ", "uzma": "عظمیٰ",
    "kiran": "کرن", "sadia": "سعدیہ", "farah": "فرح", "bushra": "بشریٰ", "asma": "اسما", "khadija": "خدیجہ",
    "lahore": "لاہور", "karachi": "کراچی", "islamabad": "اسلام آباد", "rawalpindi": "راولپنڈی",
    "faisalabad": "فیصل آباد", "multan": "ملتان", "peshawar": "پشاور", "quetta": "کوئٹہ", "pakistan": "پاکستان",
}

# English words Pakistanis use inside Urdu, as Urdu writes them, for a voice that reads only
# Urdu script (a Latin word in the middle of an Urdu sentence comes out garbled).
ENGLISH_IN_URDU: dict[str, str] = {
    "budget": "بجٹ", "family": "فیملی", "test": "ٹیسٹ", "drive": "ڈرائیو", "model": "ماڈل", "car": "کار",
    "company": "کمپنی", "ai": "اے آئی", "assistant": "اسسٹنٹ", "discount": "ڈسکاؤنٹ", "offer": "آفر",
    "booking": "بکنگ", "book": "بک", "confirm": "کنفرم", "colleague": "کولیگ", "line": "لائن", "order": "آرڈر",
    "schedule": "شیڈول", "reserve": "ریزرو", "available": "دستیاب", "save": "سیو", "note": "نوٹ", "time": "ٹائم",
    "send": "سینڈ", "email": "ای میل", "message": "میسج", "showroom": "شوروم", "engine": "انجن", "petrol": "پیٹرول",
    "diesel": "ڈیزل", "hybrid": "ہائبرڈ", "electric": "الیکٹرک", "automatic": "آٹومیٹک", "manual": "مینوئل",
    "mileage": "مائلیج", "warranty": "وارنٹی", "service": "سروس", "installment": "انسٹالمنٹ", "plan": "پلان",
    "down": "ڈاؤن", "payment": "پیمنٹ", "bank": "بینک", "loan": "لون", "price": "پرائس", "feature": "فیچر",
    "features": "فیچرز", "seat": "سیٹ", "seats": "سیٹیں", "color": "کلر", "colour": "کلر", "back": "بیک",
    "ok": "اوکے", "okay": "اوکے", "sir": "سر", "madam": "میڈم", "please": "پلیز", "sorry": "سوری",
    "thank": "تھینک", "you": "یو", "hello": "ہیلو", "demo": "ڈیمو", "motors": "موٹرز", "sk": "ایس کے",
    "john": "جان", "suv": "ایس یو وی", "sedan": "سیڈان", "mpv": "ایم پی وی", "pickup": "پک اپ",
    "breeze": "بریز", "headphones": "ہیڈفونز", "mobile": "موبائل", "laptop": "لیپ ٹاپ", "battery": "بیٹری",
    "charge": "چارج", "charging": "چارجنگ", "delivery": "ڈیلیوری", "stock": "اسٹاک", "brand": "برانڈ",
}

# Numbers 0-99 as Urdu says them; with the hundreds this covers what a sales call reads out.
_NUMBERS = (
    "صفر ایک دو تین چار پانچ چھ سات آٹھ نو دس گیارہ بارہ تیرہ چودہ پندرہ سولہ سترہ اٹھارہ انیس بیس اکیس بائیس "
    "تئیس چوبیس پچیس چھبیس ستائیس اٹھائیس انتیس تیس اکتیس بتیس تینتیس چونتیس پینتیس چھتیس سینتیس اڑتیس انتالیس "
    "چالیس اکتالیس بیالیس تینتالیس چوالیس پینتالیس چھیالیس سینتالیس اڑتالیس انچاس پچاس اکاون باون ترپن چون پچپن "
    "چھپن ستاون اٹھاون انسٹھ ساٹھ اکسٹھ باسٹھ ترسٹھ چونسٹھ پینسٹھ چھیاسٹھ سڑسٹھ اڑسٹھ انہتر ستر اکہتر بہتر تہتر "
    "چوہتر پچھتر چھہتر ستتر اٹھتر اناسی اسی اکیاسی بیاسی تراسی چوراسی پچاسی چھیاسی ستاسی اٹھاسی نواسی نوے اکانوے "
    "بانوے ترانوے چورانوے پچانوے چھیانوے ستانوے اٹھانوے ننانوے"
).split()


def _number(n: int) -> str:
    if n < 100:
        return _NUMBERS[n]
    if n < 1000:
        rest = n % 100
        return f"{_NUMBERS[n // 100]} سو" + (f" {_NUMBERS[rest]}" if rest else "")
    if n < 100_000:
        rest = n % 1000
        return f"{_number(n // 1000)} ہزار" + (f" {_number(rest)}" if rest else "")
    return str(n)  # bigger amounts come as "26 lakh": the words do the rest


# Letter by letter, for Urdu words the list does not have. Longest first.
_CONSONANTS = [
    ("chh", "چھ"), ("kh", "خ"), ("gh", "غ"), ("ch", "چ"), ("jh", "جھ"), ("th", "تھ"), ("dh", "دھ"), ("ph", "پھ"),
    ("bh", "بھ"), ("sh", "ش"), ("rh", "ڑھ"), ("k", "ک"), ("g", "گ"), ("j", "ج"), ("t", "ت"), ("d", "د"), ("n", "ن"),
    ("p", "پ"), ("b", "ب"), ("m", "م"), ("y", "ی"), ("r", "ر"), ("l", "ل"), ("w", "و"), ("v", "و"), ("s", "س"),
    ("h", "ہ"), ("q", "ق"), ("z", "ز"), ("f", "ف"), ("c", "ک"), ("x", "کس"),
]
_VOWELS = [  # (roman, inside a word, at its start, at its end)
    ("aa", "ا", "آ", "ا"), ("ai", "ے", "اے", "ے"), ("au", "و", "او", "و"), ("ee", "ی", "ای", "ی"),
    ("ei", "ے", "اے", "ے"), ("oo", "و", "او", "و"), ("ou", "و", "او", "و"), ("a", "", "ا", "ا"),
    ("i", "", "ا", "ی"), ("u", "", "ا", "و"), ("e", "ی", "ای", "ے"), ("o", "و", "او", "و"),
]
_URDU_ENDINGS = re.compile(r"(?:iye|iyega|ein|aiye|enge|engi|unga|ungi|oonga|wana|wani|wane|iyan|iyon|aat|aar)$")


def _letters(word: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(word):
        vowel = next((v for v in _VOWELS if word.startswith(v[0], i)), None)
        if vowel is not None:
            roman, inside, start, end = vowel
            out.append(start if i == 0 else end if i + len(roman) == len(word) else inside)
            i += len(roman)
            continue
        cons = next((c for c in _CONSONANTS if word.startswith(c[0], i)), None)
        if cons is not None:
            out.append(cons[1])
            i += len(cons[0])
        else:
            i += 1
    text = "".join(out)
    if word.endswith(("ain", "ein", "aan", "oon", "on")) and text.endswith("ن"):
        text = text[:-1] + "ں"  # nasal end: "hain" -> "ہیں"
    return text


def _same_sound(a: str, b: str) -> bool:
    """Spellings of one word ("mujhy"/"mujhe"), not two words the spelling table joins for
    meaning ("kijiyega" -> "karein", "sasti" -> "sasta")."""
    return a[0] == b[0] and a[-1] in "aeiouy" and b[-1] in "aeiouy" and abs(len(a) - len(b)) <= 2 or a[:-1] == b[:-1]


def _word(raw: str) -> str:
    word = raw.lower()
    if word in WORDS:
        return WORDS[word]
    if word in NAMES:
        return NAMES[word]
    one = _ONE_SPELLING.get(word, word)
    if one in WORDS and _same_sound(word, one):
        return WORDS[one]
    if one in _MARKERS or _URDU_ENDINGS.search(one):
        return _letters(one)
    return raw  # English (or a name): said as written


_PUNCTUATION = str.maketrans({"?": "؟", ",": "،", ";": "؛"})


def to_urdu_script(text: str, english_in_urdu: bool = False) -> str:
    """Roman Urdu text with its Urdu words in Urdu script and the rest unchanged.

    english_in_urdu also writes the English words and the numbers in Urdu script ("budget"
    -> "بجٹ", "25" -> "پچیس"), for a voice that reads Urdu script only. Names it does not know
    stay as written."""
    text = re.sub(r"\bassalam(?:u)?\s+o\s+alaikum\b", "السلام علیکم", text, flags=re.I)
    if english_in_urdu:
        text = re.sub(r"(\d)\s*%", r"\1 فیصد", text)
        text = re.sub(r"(?<![\d.,])\d{1,5}(?![\d.,]\d)", lambda m: _number(int(m.group())), text)
        text = re.sub(
            r"[A-Za-z]+(?:'[A-Za-z]+)?",
            lambda m: ENGLISH_IN_URDU.get(m.group().lower()) or _word(m.group()),
            text,
        )
    else:
        text = re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda m: _word(m.group()), text)
    # Urdu punctuation after Urdu words; a full stop ends an Urdu sentence as "۔".
    text = re.sub(r"(?<=[\u0600-\u06FF])\s*\.(?=\s|$)", "۔", text)
    return re.sub(r"(?<=[\u0600-\u06FF])\s*([?,;])", lambda m: m.group(1).translate(_PUNCTUATION), text)
