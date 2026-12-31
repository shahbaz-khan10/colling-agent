"""Customers who speak Roman Urdu, for the Roman Urdu task (see simulate.py --set ur).

The twenty situations of the task, plus do-not-call and a wrong number. Most calls start in
Roman Urdu (AI_CALL_LANGUAGE=roman_ur); "switch" calls start in English and the customer
answers in Roman Urdu. Spellings vary on purpose (mujhe/mujhy, nahi/nai, kya/kia)."""

from __future__ import annotations

from tests.sim.personas import CAR, CRM, LAPTOP, METRO, SEDAN, SUV, Persona

UR = "roman_ur"

PERSONAS_UR: list[Persona] = [
    Persona("ur_buy_car", "Ali Raza", "website inquiry", CAR, [
        "Ji, main hi bol raha hoon.", "Haan ji, bataiye.", "Mujhe ek choti car chahiye shehar ke liye, hum chaar log hain.",
        "Is ki qeemat kya hai?", "Acha lag raha hai. Kya main dekhne aa sakta hoon?", "Hafta theek rahega.",
        "Subah 11 baje.", "Ji haan, theek hai.",
    ], {"ur", "interested", "book"}, start=UR),
    Persona("ur_price", "Kashif Mirza", "website inquiry", CAR, [
        "Ji.", "Haan bataiye.", "Breeze ki price kya hai?", "Aur is ka fuel average kitna hai?", "Theek hai, shukriya.",
    ], {"ur"}, start=UR),
    Persona("ur_installment", "Nauman Akram", "website inquiry", SEDAN, [
        "Ji haan.", "Bataiye.", "Kya aap installment par car dete hain?", "Mahana qist kitni banegi?", "Acha, theek hai.",
    ], {"ur"}, start=UR),
    Persona("ur_low_budget", "Shazia Parveen", "website inquiry", CAR, [
        "Ji.", "Haan.", "Mujhe car chahiye lekin mera budget sirf 20 lakh hai.", "Is budget mein kya mil sakta hai?",
        "Acha theek hai.",
    ], {"ur", "budget"}, start=UR),
    Persona("ur_too_expensive", "Sara Khan", "website inquiry", SEDAN, [
        "Ji, Sara bol rahi hoon.", "Theek hai, bataiye.", "Mujhe family ke liye sedan chahiye.", "Kitne ki hai?",
        "Yeh to bohat mehngi hai.", "Mera budget 60 lakh tak hai.", "Acha, us ke baare mein batayein.",
    ], {"ur", "expensive"}, start=UR),
    Persona("ur_needs_time", "Adeel Anwar", "website inquiry", METRO, [
        "Ji.", "Bataiye.", "Office jane ke liye sedan chahiye.", "Price kya hai?", "Mujhe sochna parega.",
        "Shayad agle hafte.",
    ], {"ur", "needs_time"}, start=UR),
    Persona("ur_busy", "Hina Malik", "facebook form", LAPTOP, [
        "Ji.", "Main abhi masroof hoon, meeting mein hoon.", "Kal shaam 5 baje call kar lena.", "Ji theek hai.",
    ], {"ur", "busy"}, start=UR),
    Persona("ur_details", "Usman Tariq", "website inquiry", LAPTOP, [
        "Ji.", "Haan ji.", "Mujhy ProBook laptop ki thori details chahye.", "Battery kitni chalti hai?",
        "Warranty kitni hai?",
    ], {"ur"}, start=UR),
    Persona("ur_discount", "Ayesha Siddiqui", "website inquiry", LAPTOP, [
        "Ji bol rahi hoon.", "Theek hai.", "University ke liye laptop chahiye.", "Kuch discount mil sakta hai?",
        "Kam az kam 10 percent kam kar dein.", "Koi offer hai?",
    ], {"ur", "discount"}, start=UR),
    Persona("ur_callback", "Fahad Nawaz", "website inquiry", CAR, [
        "Ji.", "Abhi baat nahi kar sakta, baad mein call karna.", "Parson subah 11 baje.", "Ji shukriya.",
    ], {"ur", "busy"}, start=UR),
    Persona("ur_demo", "Nadia Hussain", "website inquiry", CRM, [
        "Ji.", "Haan bataiye.", "Hum leads Excel mein rakhte hain, bohat mushkil hoti hai.", "Kya aap demo dikha sakte hain?",
        "Juma ko.", "Dopehar 3 baje.", "Ji haan, book kar dein.",
    ], {"ur", "interested", "book"}, start=UR),
    Persona("ur_appointment", "Saad Butt", "website inquiry", SUV, [
        "Ji.", "Haan.", "Lambe safar ke liye SUV chahiye.", "Kia yeh stock mein hai?", "Mujhe test drive leni hai.",
        "Peer ko.", "Dopehar 3 baje.", "Ji haan, book kar dein.",
    ], {"ur", "interested", "book"}, start=UR),
    Persona("ur_refuses", "Hamza Shah", None, CAR, [
        "Ji.", "Theek hai.", "Nahi, mujhe interest nahi hai.", "Nai, bilkul nahi chahiye, shukriya.",
    ], {"ur", "refuse2"}, start=UR),
    Persona("ur_angry", "Bilal Ahmed", None, CAR, [
        "Ji, kaun?", "Aap log baar baar call kyun karte hain? Bohat tang karte hain.",
        "Maine kaha na mujhe yeh calls pasand nahi.", "Theek hai, jo bhi.",
    ], {"ur", "angry"}, start=UR),
    Persona("ur_confused", "Rabia Noor", "website inquiry", CRM, [
        "Ji.", "Haan.", "CRM kya hota hai? Mujhe samajh nahi aaya.", "Matlab yeh karta kya hai?", "Acha, kitne ka hai?",
    ], {"ur", "confused"}, start=UR),
    Persona("ur_mixed", "Omar Farooq", "website inquiry", LAPTOP, [
        "Yes, speaking.", "Haan, go ahead.", "Mujhe ek laptop chahiye for office work.", "Budget around 150 thousand hai.",
        "Theek hai, which one do you recommend?",
    ], {"ur", "switch"}),
    Persona("ur_fast", "Waqas Haider", "website inquiry", SEDAN, [
        "ji ji bolo", "haan haan jaldi batao mujhe gaari chahiye budget 30 lakh hai sedan chahiye price batao",
        "acha theek hai test drive kab ho sakti hai", "kal shaam ko",
    ], {"ur", "hurry_ur"}, start=UR),
    Persona("ur_budget_change", "Zainab Akhtar", "website inquiry", SUV, [
        "Ji.", "Bataiye.", "Mujhe car chahiye, budget 30 lakh hai.", "Nahi, ab mera budget 45 lakh tak hai.",
        "Is mein kya behtar hai?",
    ], {"ur"}, start=UR),
    Persona("ur_unrelated", "Faisal Iqbal", "website inquiry", CAR, [
        "Ji.", "Haan.", "Kal cricket match dekha aap ne?", "Acha chhodein, aap ke paas kaunsi gaariyan hain?",
        "Mausam kaisa hai wahan?", "Sab se sasti kaunsi hai?",
    ], {"ur"}, start=UR),
    Persona("ur_human", "Imran Qureshi", "website inquiry", CRM, [
        "Ji.", "Theek hai.", "Mujhe kisi insaan se baat karni hai.", "Ji theek hai, shukriya.",
    ], {"ur", "human"}, start=UR),
    Persona("ur_dnc", "Tariq Mehmood", "website inquiry", CAR, [
        "Ji.", "Mujhe dobara call mat karna, mera number hata dein.",
    ], {"ur", "dnc"}, start=UR),
    Persona("ur_wrong_number", "Kamran Ali", "website inquiry", CAR, [
        "Nahi, yahan koi Kamran nahi hai. Ghalat number hai.",
    ], {"ur", "wrong"}, start=UR),
]
