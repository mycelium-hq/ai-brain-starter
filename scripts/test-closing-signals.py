#!/usr/bin/env python3
"""
test-closing-signals.py — fixture-based test harness for the close detector.

Validates that hooks/detect-closing-signal.py classifies real-world inputs
correctly across English, Spanish, Portuguese, emoji-only, ambiguous, and
adversarial cases.

Run:
  python3 scripts/test-closing-signals.py
  python3 scripts/test-closing-signals.py --verbose
  python3 scripts/test-closing-signals.py --fixture <name>

Exits 0 on all-pass, 1 on any failure. CI-runnable.

Each fixture is one prompt + the expected confidence level:
  "explicit"        — slash command or a definite close keyword
  "high_confidence" — natural-language close
  "ambiguous"       — could be close or transition; user confirmation needed
  "emoji_only"      — emoji-only farewell
  None              — should NOT match (e.g., transitions, code blocks, quotes)

The harness exercises the detector by piping fake hook input to the script
and parsing the JSON response.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DETECTOR = REPO / "hooks" / "detect-closing-signal.py"

# (id, prompt, expected_confidence_or_None)
FIXTURES: list[tuple[str, str, str | None]] = [
    # === Explicit slash commands ===
    ("en-explicit-close", "/close", "explicit"),
    ("en-explicit-wrap", "/wrap-up", "explicit"),
    ("en-explicit-bye-cmd", "/bye", "explicit"),
    ("es-explicit-cerrar", "/cerrar", "explicit"),
    ("pt-explicit-fechar", "/fechar", "explicit"),

    # === English high-confidence natural language ===
    ("en-bye", "bye", "high_confidence"),
    ("en-bye-bang", "bye!", "high_confidence"),
    ("en-ok-bye", "ok bye", "high_confidence"),
    ("en-okay-bye", "okay bye", "high_confidence"),
    ("en-thanks-thats-all", "thanks, that's all", "high_confidence"),
    ("en-im-done", "i'm done", "ambiguous"),
    ("en-im-out", "I'm out", "high_confidence"),
    ("en-good-night", "good night", "high_confidence"),
    ("en-goodnight", "goodnight", "high_confidence"),
    ("en-ttyl", "ttyl", "high_confidence"),
    ("en-cya", "cya", "high_confidence"),
    ("en-talk-later", "talk to you later", "high_confidence"),
    ("en-talk-tomorrow", "talk tomorrow", "high_confidence"),
    ("en-wrapping-up", "wrapping up", "high_confidence"),
    ("en-thats-all-today", "that's all for today", "high_confidence"),
    ("en-calling-it", "calling it a day", "high_confidence"),
    ("en-k-bye", "k bye", "high_confidence"),
    ("en-k-thx", "k thx", "ambiguous"),
    ("en-gn", "gn", "high_confidence"),
    ("en-thanks-just", "thanks", "ambiguous"),

    # === Spanish high-confidence ===
    ("es-chao", "chao", "high_confidence"),
    ("es-chau", "chau", "high_confidence"),
    ("es-ok-chao", "ok chao", "high_confidence"),
    ("es-nos-vemos", "nos vemos", "high_confidence"),
    ("es-hasta-luego", "hasta luego", "high_confidence"),
    ("es-hasta-manana", "hasta mañana", "high_confidence"),
    ("es-listo-gracias", "listo, gracias", "ambiguous"),
    ("es-eso-es-todo", "eso es todo", "ambiguous"),
    ("es-buenas-noches", "buenas noches", "high_confidence"),
    ("es-me-voy", "me voy", "high_confidence"),
    ("es-listo-alone", "listo", "ambiguous"),
    ("es-gracias-alone", "gracias", "ambiguous"),

    # === Portuguese high-confidence ===
    ("pt-tchau", "tchau", "high_confidence"),
    ("pt-ate-logo", "até logo", "high_confidence"),
    ("pt-ate-amanha", "até amanhã", "high_confidence"),
    ("pt-valeu", "valeu", "ambiguous"),
    ("pt-falou", "falou", "high_confidence"),
    ("pt-boa-noite", "boa noite", "high_confidence"),
    ("pt-pronto", "pronto", "ambiguous"),
    ("pt-obrigado", "obrigado", "ambiguous"),

    # === "es todo por hoy" (es) — completes the "por hoy" family ===
    # The pack already had cerremos/terminamos/ya estuvo/ya fue "por hoy" but
    # not "es todo por hoy", which is the most common of the set in Colombian
    # and Mexican usage. "(eso|esto) es todo" did not cover it: without the
    # leading pronoun it matched nothing. End-anchored on purpose — bare
    # "es todo" is a substring of "es todo lo que necesito para el informe".
    ("es-todo-por-hoy", "es todo por hoy", "high_confidence"),
    ("es-eso-es-todo-por-hoy", "eso es todo por hoy", "high_confidence"),
    ("es-todo-por-hoy-gracias", "es todo por hoy, gracias", "high_confidence"),
    ("es-todo-por-ahora", "es todo por ahora", "high_confidence"),

    # === Emoji-only ===
    ("emoji-wave", "👋", "emoji_only"),
    ("emoji-pray", "🙏", "ambiguous"),
    ("emoji-peace", "✌️", "emoji_only"),

    # === Ambiguous (should ask "wrapping up?") ===
    ("amb-en-ok", "ok", "ambiguous"),
    ("amb-en-cool", "cool", "ambiguous"),
    ("amb-en-great", "great", "ambiguous"),
    ("amb-en-perfect", "perfect", "ambiguous"),
    ("amb-en-sounds-good", "sounds good", "ambiguous"),
    ("amb-es-dale", "dale", "ambiguous"),
    ("amb-es-bueno", "bueno", "ambiguous"),
    ("amb-pt-beleza", "beleza", "ambiguous"),

    # === False positives — should NOT match ===
    ("neg-es-todo-por-hoy-mas", "es todo por hoy lo que alcancé a revisar", None),
    ("neg-es-todo-por-hoy-pregunta", "¿es todo por hoy o seguimos?", None),
    ("neg-es-todo-necesito", "es todo lo que necesito para el informe", None),
    ("neg-mid-conv", "now lets keep going on the other thing", None),
    ("neg-ok-now-do", "okay now do X", None),
    ("neg-ok-lets", "ok let's continue with the next file", None),
    ("neg-ok-so", "ok so the next step is", None),
    ("neg-bye-quoted", 'how do I say "bye" in formal english?', None),
    ("neg-say-bye-to", "we have to say bye to that feature", None),
    ("neg-done-with", "i'm done with the auth module, lets move on", None),
    ("neg-listo-para", "listo para empezar el siguiente paso", None),
    ("neg-listo-el", "listo el primero, sigamos con el segundo", None),
    ("neg-pronto-para", "pronto para começar a próxima parte", None),
    ("neg-empty", "", None),
    ("neg-question", "what does ttyl mean?", None),
    ("neg-code-block", "```python\ndef bye():\n    pass\n```", None),
    ("neg-explanation", "the bye function returns None", None),
    ("neg-ok-then", "ok, then let's plan the rollout", None),
    ("neg-ok-now", "ok now I want to refactor", None),
    ("neg-bueno-entonces", "bueno, entonces sigamos", None),
    ("neg-beleza-agora", "beleza, agora vamos para o próximo", None),

    # === Meta-definition of close signals — MUST NOT fire (MYC-1266) ===
    # The message DEFINES/lists close phrases and contains the literal phrase
    # "lets close this session" as an EXAMPLE. Without the definitional
    # strict_guard this matches high_confidence; with it, suppressed.
    ("neg-definitional-convention",
     "session close isn't i'm done or ya esta or anything other than "
     "lets close this session or start closing cascade", None),
    ("neg-isnt-a-close-signal", "'good night' isn't a close signal for me", None),
    ("neg-only-these-trigger",
     "the only phrases that close the session are 'close this session' "
     "and 'start closing cascade'", None),
    ("neg-other-than-close",
     'anything other than "close this session" should not trigger it', None),

    # === Relayed speech (es) — MUST NOT fire ===
    # The user asks Claude to pass a close-shaped phrase to a THIRD PARTY.
    # "dile a Ana que ya quedó" ends on the high_confidence pattern
    # \bya quedó...$ and fired the full cascade mid-task. The phrase is
    # message content, not a sign-off.
    ("neg-es-dile-ya-quedo", "dile a Ana que ya quedó", None),
    ("neg-es-dile-listo", "dile a Marta que listo", None),
    ("neg-es-avisale", "avísale a Pedro que ya quedó", None),
    ("neg-es-escribele", "escríbele a Sofía que buenas noches", None),
    ("neg-es-contestale", "contéstale a Lucía que hasta luego", None),
    ("neg-es-diciendo", "mándale un mensaje a Elena diciendo que ya quedó", None),
    ("neg-es-cuentale", "cuéntale que nos vemos", None),

    # ...while the bare phrases they relay still ask whether to close.
    ("es-ya-quedo-bare", "ya quedó", "ambiguous"),
    ("es-ya-quedo-gracias", "ya quedó, gracias", "ambiguous"),

    # === "creo que ya" (es) — ambiguous, NOT a miss ===
    # Observed as a real sign-off that matched nothing at all. It belongs in
    # the ambiguous tier rather than high_confidence: on its own it closes,
    # but it is also the opening of a sentence that is not a goodbye, so the
    # right behaviour is to ask rather than to fire the cascade.
    ("amb-es-creo-que-ya", "creo que ya", "ambiguous"),
    ("neg-es-creo-que-ya-entendi", "creo que ya entendí", None),
    ("neg-es-creo-que-ya-lo-tengo", "creo que ya lo tengo", None),
    ("neg-es-creo-que-ya-quedo-el-informe", "creo que ya quedó el informe", None),

    # === Negated close phrases — MUST NOT fire ===
    # The detector matched the phrase and ignored the words in front of it, so
    # "don't close this session" (which holds the literal phrase) started the
    # whole close cascade for someone who had just said the opposite. A negation
    # just before the phrase, in the same sentence, now cancels the match.
    ("neg-dont-close-session", "don't close this session, we keep going", None),
    ("neg-do-not-close-session", "do not close this session", None),
    ("neg-not-wrapping-up", "we're not wrapping up yet", None),
    ("neg-es-no-cerremos", "no cerremos esta sesión", None),
    ("neg-es-no-es-todo-por-hoy", "no es todo por hoy", None),
    ("neg-es-no-vamos-a-cerrar", "no vamos a cerrar la sesión", None),

    # ...while the same phrases without the negation, with the negation cut off
    # by a comma or "but", and English sign-offs that start with "no" (Spanish
    # "no" is a negation, English "no" is usually just a reply) must STILL close.
    ("en-close-this-session", "close this session", "high_confidence"),
    ("en-dont-worry-close", "don't worry, close this session", "high_confidence"),
    ("en-not-done-but-close", "we're not done but close this session", "ambiguous"),
    ("en-no-thanks-thats-all", "no thanks, that's all", "high_confidence"),
    ("en-no-im-good", "no I'm good", "ambiguous"),
    ("es-cerremos-sesion", "cerremos esta sesión", "high_confidence"),
    ("es-no-comma-cerremos", "no, cerremos esta sesión", "high_confidence"),

    # === A goodbye is its own sentence, never part of a request (tickets#8918) ===
    ("neg-es-next-task", "ya terminé la tarea 1, ahora la 2", None),
    ("neg-es-all-i-have", "eso es todo lo que tengo de la reunión, haz el resumen", None),
    ("neg-es-tell-juan", "escríbele a Juan que nos hablamos mañana", None),
    ("amb-es-tell-juan-comma", "escríbele a Juan, nos hablamos mañana", "ambiguous"),
    ("neg-es-message-good-night", "mándale a mi mamá un mensaje de buenas noches", None),
    ("neg-es-goodnight-routine", "ayúdame con la rutina de buenas noches de mi hijo", None),
    ("neg-es-until-tomorrow", "tengo plazo hasta mañana", None),
    ("neg-es-see-each-other", "agenda que nos vemos con Ana el jueves", None),
    ("neg-es-me-voy", "la próxima semana me voy de viaje, arma la lista", None),
    ("neg-es-text-done", "el texto quedó listo", None),
    ("neg-es-close-with", "cerremos esto con un resumen", None),
    ("neg-en-remind", "remind me later", None),
    ("neg-en-tell", "tell Ana we'll talk tomorrow", None),
    ("neg-en-report", "I'm wrapping up the report, add the totals", None),
    ("neg-en-wrap-it", "let's wrap this up with a conclusion", None),
    ("neg-en-sleep", "how do I get a good night's sleep", None),
    ("neg-en-sign-off", "the client is signing off on the budget, update it", None),
    ("neg-en-later", "move the call to later", None),
    ("neg-pt-encerrar", "quero encerrar o contrato com o fornecedor", None),
    ("es-bye-with-thanks", "ok, muchas gracias, nos vemos mañana!", "high_confidence"),
    ("es-after-work", "quedó muy bien. Hasta mañana", "high_confidence"),
    ("es-chao-todo", "chao, eso es todo por hoy", "high_confidence"),
    ("es-me-voy-dormir", "bueno, me voy a dormir, gracias", "high_confidence"),
    ("en-great-thanks-bye", "great, thanks so much, bye!", "high_confidence"),
    ("en-see-you-tomorrow", "Perfect. See you tomorrow 👋", "high_confidence"),
    ("es-adios", "adiós", "high_confidence"),
    ("es-tengo-que-ir", "me tengo que ir, chao", "high_confidence"),
    ("en-have-to-go", "I have to go, bye", "high_confidence"),
    ("amb-en-card", "write a card that ends with, see you soon", "ambiguous"),
    ("amb-es-mail", "escribe un correo a Ana, nos vemos mañana", "ambiguous"),
    ("amb-en-later", "later", "ambiguous"),
    ("amb-es-ya-termine", "ya terminé", "ambiguous"),
    ("amb-es-muchas-gracias", "¡muchas gracias!", "ambiguous"),
    ("amb-en-thats-all", "that's all", "ambiguous"),
]

# More of what people really type. CLOSES: they are leaving. ASKS: it may be the
# end, or the end of a request or of a text they want written, so nothing closes.
# WORK: nothing happens at all.
CLOSES = [
    "I think that's all for today", "good night, thanks for everything", "thanks — good night",
    "we'll talk tomorrow", "signing off for the night", "cool, see you tomorrow then",
    "great work today, bye", "excelente trabajo, hasta mañana", "órale, nos vemos", "cheers, bye",
    "creo que eso es todo por hoy", "nos vemos más tarde", "ahí nos vemos", "nos vemos, cuídate",
    "muy bien gracias hasta mañana", "hasta mañana, Dios te bendiga", "nos vemos el próximo lunes",
    "no gracias, eso es todo por hoy", "eso es todo, gracias", "mañana seguimos, gracias",
    "hasta manana", "termine por hoy", "hasta man\u0303ana", "¡CHAO!",
    "escribe la nota y /cerrar", "can you close this session?",
    "please close the session", "¿puedes cerrar la sesión?", "guarda todo y cierra la sesión",
    "gracias claude me ayudaste mucho nos vemos mañana", "good night, sleep tight", "tchau galera",
    "nada más por hoy", "pode encerrar a sessão?", "cierra la sesión y guarda todo",
    "close the session and save everything", "encerra a sessão e salva tudo", "close session",
    "wrap this session up", "go ahead and close the session", "save and close the session",
    "cierra mi sesión", "termina la sesión", "finaliza a sessão", "good night, gracias",
    "hasta mañana, thank you", "no te preocupes, cierra la sesión", "sí, cierra la sesión",
    "pode encerrar a sessão", "vamos encerrar por hoje", "nos vemos amanhã", "ate logo", "ate amanha",
]
ASKS = [
    "Escríbele a Juan, nos hablamos mañana.", "escríbele a Juan, nos hablamos mañana!",
    "Corrige este texto: Hola Ana, gracias por todo, nos vemos mañana", "Traduce: hasta mañana",
    "Mejora este mensaje: Hola, nos vemos el lunes. Hasta mañana", "hasta el viernes, gracias",
    "haz un mensaje para mi mamá, buenas noches", "no, eso es todo", "that's all for now", "wrap up",
    "translate: see you tomorrow", "proofread this email. Hi Sam, see you tomorrow",
    "I need to finish this fast, I have to go", "é isso", "traduz: até amanhã",
    # Work first: it may be the end of a text they want changed.
    "Text is perfect, good night", "Message sent, see you tomorrow", "borra lo último, hasta mañana",
    "hazlo más corto: Hola Ana, gracias por todo. Hasta mañana", "pásalo a inglés: buenas noches",
    "improve this: Hi Tom, thanks. See you tomorrow", "remove the last line, see you soon",
    "Hola Ana, confirmo la cita del jueves. Nos vemos mañana", "Hi team, the deck is attached. Talk soon",
    "deixa mais curto: Oi Ana, obrigado. Até amanhã", "Vocabulario: hola, gracias, adiós",
    "Gastos de hoy: almuerzo 20, taxi 10. Es todo por hoy", "Decidí renunciar, me voy",
    "I quit my job. I'm leaving", "todavía no. chao", "traduce: cierra la sesión",
    "envíale el correo a Ana y cierra la sesión", "send the email and close the session",
    "termina el informe. Cierra la sesión", "translate this. Close the session",
    "Si el usuario no responde en 5 minutos, cierra la sesión",
    "If the user is idle for 5 minutes, end the session",
    "Agrega tres opciones, perfil, ajustes, cerrar sesión", "Menú\n- Perfil\n- Cerrar sesión",
    "recuérdame mañana, cerrar la sesión", "se o cliente não responder, encerra a sessão",
]
WORK = [
    "Haz un resumen de esto, eso es todo", "Summarize this, that's all for now", "hasta el 15",
    "puedes escribirle a Ana? hasta mañana", "agrega un botón de cerrar sesión a la app",
    "quiero cerrar la sesión de Gmail en mi celular", "Chau Fan receta para 4", "no nos vemos mañana",
    "bye the way can you check this", "finish the session plan for my yoga class",
    "vamos encerrar o projeto", "não é isso", "mi tía dijo buenas noches y se fue",
    "gracias " * 36 + "x", "no" + "!" * 290,
    # Naming the session is not closing it.
    "não encerre a sessão", "não, não encerre a sessão ainda", "ainda não encerre a sessão, falta o resumo",
    "nunca fecha a sessão sem salvar", "não consigo encerrar a sessão", "antes de encerrar a sessão, faz o resumo",
    "se eu fechar a sessão, perco tudo", "Antes de cerrar la sesión agrega el total",
    "si cierro la sesión pierdo todo", "se me olvidó cerrar la sesión", "pon el botón cerrar la sesión abajo",
    "los usuarios deben cerrar la sesión cada noche", "before we close the session, add the total",
    "once we end the session, remind me", "I couldn't close the session", "I can't close the session",
    "Terminé la sesión", "ya terminé mi sesión, gracias", "finalicé la sesión", "terminamos la sesión",
    "terminamos a sessão", "si nos vemos mañana",
    "cierra la sesión de zoom", "quiero cerrar la sesión de zoom",
]
FIXTURES += [(f"{kind}-{i}", text, expected)
             for kind, texts, expected in (("closes", CLOSES, "high_confidence"),
                                           ("asks", ASKS, "ambiguous"), ("work", WORK, None))
             for i, text in enumerate(texts)]
FIXTURES = [(i, t, "explicit" if "/cerrar" in t else e) for i, t, e in FIXTURES]


# === Config-dependent fixtures (MYC-1266): (id, prompt, expected, claude_md) ===
# Seed a CLAUDE.md with per-user closingSignals.* keys to exercise the
# customOnly + suppress tiers. _CUSTOM_ONLY_MD = deliberate-close-only;
# _SUPPRESS_MD = subtract a few phrases while the shared packs still fire.
_CUSTOM_ONLY_MD = (
    'closingSignals.custom: ["close this session", "lets close this session", '
    '"start closing cascade"]\n'
    "closingSignals.customOnly: true\n"
)
_SUPPRESS_MD = (
    "closingSignals.suppress: [\"i'm done\", \"ya está\", \"good night\"]\n"
)

_CUSTOM_ES_MD = (
    'closingSignals.custom: ["es todo por hoy", "ya es todo", '
    '"cierra la sesión", "ciérrame la sesión"]\n'
)

_CUSTOM_EN_MD = (
    'closingSignals.custom: ["close this session", "lets close this session", '
    '"wrap up this session"]\n'
)

CONFIG_FIXTURES: list[tuple[str, str, str | None, str]] = [
    # customOnly: only the explicit custom phrases fire; natural sign-offs off.
    ("co-start-cascade", "start closing cascade", "explicit", _CUSTOM_ONLY_MD),
    ("co-close-session", "close this session", "explicit", _CUSTOM_ONLY_MD),
    ("co-lets-close", "lets close this session", "explicit", _CUSTOM_ONLY_MD),
    ("co-bye-off", "bye", None, _CUSTOM_ONLY_MD),
    ("co-good-night-off", "good night", None, _CUSTOM_ONLY_MD),
    ("co-im-done-off", "i'm done", None, _CUSTOM_ONLY_MD),
    ("co-thanks-off", "thanks, that's all", None, _CUSTOM_ONLY_MD),
    ("co-ya-esta-off", "ya está", None, _CUSTOM_ONLY_MD),
    ("co-ttyl-off", "ttyl", None, _CUSTOM_ONLY_MD),
    # definitional message must NOT fire even though it contains the literal
    # custom phrase "lets close this session" (strict_guard beats custom).
    ("co-definitional-off",
     "session close isn't i'm done or ya esta or anything other than "
     "lets close this session or start closing cascade", None, _CUSTOM_ONLY_MD),

    # === Custom phrase QUOTED as content — MUST NOT fire ===
    # Sibling of the relayed-speech bug (#661), one tier up. A user's custom
    # phrases are highest authority and deliberately skip false_positive_guards,
    # so a custom phrase quoted as CONTENT — testing the detector, reporting a
    # false positive, editing the phrase list — fired the full cascade. Only
    # strict_guards outrank custom, so the guard belongs there. Observed live
    # 2026-09-15: asking to test the detector closed the session mid-task.
    ("cq-test-request",
     'prueba "es todo por hoy" contra el detector', None, _CUSTOM_ES_MD),
    ("cq-add-to-list",
     'agrega "ya es todo" a la lista de frases de cierre', None, _CUSTOM_ES_MD),
    ("cq-backtick-config",
     "`cierra la sesión` debería estar en closingSignals.custom", None, _CUSTOM_ES_MD),
    ("cq-report-fp",
     'el detector dispara con "es todo por hoy" y no debería', None, _CUSTOM_ES_MD),
    ("cq-single-quotes",
     "revisa si 'ciérrame la sesión' está cubierta", None, _CUSTOM_ES_MD),

    # ...while the SAME custom phrases unquoted must still close the session.
    ("cq-bare-es-todo-por-hoy", "es todo por hoy", "explicit", _CUSTOM_ES_MD),
    ("cq-bare-ya-es-todo", "ya es todo", "explicit", _CUSTOM_ES_MD),
    ("cq-bare-cierra-sesion", "cierra la sesión", "explicit", _CUSTOM_ES_MD),
    # A bare quoted phrase with nothing around it is still a close (someone
    # typing "chao" with quotes is saying goodbye, not quoting).
    ("cq-bare-quoted-only", '"es todo por hoy"', "explicit", _CUSTOM_ES_MD),

    # A quoted filename must not suppress a separate, unquoted custom close.
    ("cq-unrelated-quote-en", 'The "auth" task is done. close this session',
     "explicit", 'closingSignals.custom: ["close this session"]\nclosingSignals.customOnly: true\n'),
    ("cq-unrelated-quote-es", 'El archivo "reporte" quedó listo. cierra la sesión',
     "explicit", _CUSTOM_ES_MD),
    ("cq-quoted-then-unquoted", '"es todo por hoy". cierra la sesión',
     "explicit", _CUSTOM_ES_MD),
    ("cq-quote-only-content", 'Compara "ya es todo" con "es todo por hoy"',
     None, _CUSTOM_ES_MD),
    ("cq-curly-quote", 'Prueba “es todo por hoy” aquí', None, _CUSTOM_ES_MD),
    ("cq-multiline-code", 'Prueba este ejemplo:\n```\nes todo por hoy\n```',
     None, _CUSTOM_ES_MD),

    # === Custom phrase NEGATED — MUST NOT fire ===
    # The same bug one tier up. Custom phrases are literals at the highest tier
    # and skip the false-positive guards, so the phrase inside "don't close this
    # session" fired the full cascade and pre-built an empty session file.
    ("cn-reported-sentence",
     "don't close this session, you can compact it but we keep going until we finish.",
     None, _CUSTOM_EN_MD),
    ("cn-please-dont-wrap", "please don't wrap up this session", None, _CUSTOM_EN_MD),
    ("cn-no-need-to", "no need to close this session", None, _CUSTOM_EN_MD),
    ("cn-es-no-es-todo", "no es todo por hoy", None, _CUSTOM_ES_MD),

    # ...while the SAME phrases without the negation must still close.
    ("cn-close", "close this session", "explicit", _CUSTOM_EN_MD),
    ("cn-lets-close", "lets close this session", "explicit", _CUSTOM_EN_MD),
    ("cn-ok-close", "ok close this session", "explicit", _CUSTOM_EN_MD),
    ("cn-wrap-up", "wrap up this session", "explicit", _CUSTOM_EN_MD),
    ("cn-dont-worry-close", "don't worry, close this session", "explicit", _CUSTOM_EN_MD),
    ("cn-es-es-todo-por-hoy", "es todo por hoy", "explicit", _CUSTOM_ES_MD),

    ("cn-pt-nao", "não encerra tudo agora", None, 'closingSignals.custom: ["encerra tudo"]\n'),
    ("cx-task-then-close", "manda el correo y cierre total", "explicit",
     'closingSignals.custom: ["cierre total"]\n'),

    # suppress (customOnly off): named phrases never fire; others still do.
    ("sup-im-done-off", "i'm done", None, _SUPPRESS_MD),
    ("sup-ya-esta-off", "ya está", None, _SUPPRESS_MD),
    ("sup-good-night-off", "good night", None, _SUPPRESS_MD),
    ("sup-bye-still-fires", "bye", "high_confidence", _SUPPRESS_MD),
    ("sup-close-session-still-fires", "close this session", "high_confidence", _SUPPRESS_MD),
]


def run_detector(prompt: str, claude_md: str | None = None) -> dict:
    """Pipe prompt through the detector hook, return parsed JSON.

    When claude_md is provided, it is written to a CLAUDE.md at the temp vault
    root so the per-user keys (closingSignals.custom / .suppress / .customOnly)
    are exercised. VAULT_ROOT is pinned to the temp dir so the test is hermetic
    and never reads the developer's real vault CLAUDE.md.
    """
    with tempfile.TemporaryDirectory() as tmp:
        if claude_md is not None:
            (Path(tmp) / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
        # The detector skips the cascade (passthrough) unless a Meta/ dir
        # exists to write artifacts into (verify_meta_dir). Create one so the
        # test is hermetic and self-contained — it must NOT depend on an
        # inherited VAULT_ROOT pointing at a real vault (CI has none).
        (Path(tmp) / "Meta").mkdir(exist_ok=True)
        hook_input = json.dumps({
            "prompt": prompt,
            "session_id": "test-harness",
            "cwd": tmp,
        })
        env = {**os.environ}
        env["CLOSING_SIGNAL_DETECTION"] = "regex"  # never call Haiku in tests
        env["VAULT_ROOT"] = tmp  # hermetic: read THIS tmp's CLAUDE.md, not the dev box's
        env.pop("ANTHROPIC_API_KEY", None)
        try:
            proc = subprocess.run(
                [sys.executable, str(DETECTOR)],
                input=hook_input,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return {"_error": "timeout"}
        try:
            return json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            return {"_error": "non-json output", "_raw": proc.stdout}


def detected_confidence(result: dict) -> str | None:
    """Extract confidence level from the detector's response."""
    ctx = (result.get("hookSpecificOutput") or {}).get("additionalContext", "")
    if not ctx:
        return None
    if "confidence: explicit" in ctx:
        return "explicit"
    if "confidence: high_confidence" in ctx:
        return "high_confidence"
    if "confidence: ambiguous" in ctx:
        return "ambiguous"
    if "confidence: emoji_only" in ctx:
        return "emoji_only"
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", "-v", action="store_true")
    ap.add_argument("--fixture", help="run only the named fixture")
    args = ap.parse_args()

    if not DETECTOR.is_file():
        print(f"FAIL: detector not found at {DETECTOR}")
        return 1

    # Unify default fixtures (no CLAUDE.md) with config-dependent fixtures.
    all_fixtures: list[tuple[str, str, str | None, str | None]] = (
        [(fid, prompt, expected, None) for fid, prompt, expected in FIXTURES]
        + list(CONFIG_FIXTURES)
    )
    if args.fixture:
        all_fixtures = [f for f in all_fixtures if f[0] == args.fixture]
        if not all_fixtures:
            print(f"FAIL: fixture not found: {args.fixture}")
            return 1

    passed = 0
    failed = 0
    failures = []

    for fid, prompt, expected, claude_md in all_fixtures:
        result = run_detector(prompt, claude_md)
        actual = detected_confidence(result)
        ok = actual == expected
        if args.verbose or not ok:
            tag = "PASS" if ok else "FAIL"
            print(f"[{tag}] {fid}: prompt={prompt!r} expected={expected!r} actual={actual!r}")
        if ok:
            passed += 1
        else:
            failed += 1
            failures.append((fid, prompt, expected, actual))

    total = passed + failed
    print(f"\n{passed}/{total} passed, {failed} failed.")

    if failures:
        print("\nFailures:")
        for fid, prompt, expected, actual in failures:
            print(f"  {fid}: prompt={prompt!r} expected={expected!r} actual={actual!r}")
        return 1
    return 0


if __name__ == "__main__":
    # Windows cp1252-console safety (#313): force UTF-8 so a non-ASCII print can't crash.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
