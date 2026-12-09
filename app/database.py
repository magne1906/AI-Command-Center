from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from .config import DATA_DIR, DB_PATH


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


DEFAULT_SKILLS: list[dict[str, Any]] = [
    {
        "id": "skill-seo-audit",
        "name": "SEO-аудит и микроразметка Schema.org",
        "category": "SEO",
        "description": "Проверка мета-тегов, заголовков H1-H3, OpenGraph, JSON-LD, robots.txt, sitemap и Core Web Vitals.",
        "instructions": (
            "1. Проверь наличие и уникальность `<title>` (50–60 символов) и `<meta name=\"description\">` (140–160 символов).\n"
            "2. Проверь строгую иерархию заголовков: ровно один `<h1>` на страницу, логичная структура `<h2>`–`<h3>` без пропусков.\n"
            "3. Проверь `canonical`, OpenGraph (`og:title`, `og:description`, `og:image`, `og:type`), Twitter Cards и атрибуты `alt` у изображений.\n"
            "4. Предложи или внедряй валидную JSON-LD разметку `Schema.org` под тип страницы (`WebSite`, `Article`, `Product`, `FAQPage`, `SoftwareApplication`).\n"
            "5. Проверь технические факторы индексации: `robots.txt`, `sitemap.xml`, человекопонятные URL, внутреннюю перелинковку и отсутствие дублей."
        ),
    },
    {
        "id": "skill-marketing-cro",
        "name": "Маркетинг, позиционирование и CRO",
        "category": "Маркетинг",
        "description": "Разработка офферов, воронок конверсии, структуры продающих страниц, A/B-гипотез и контент-стратегии.",
        "instructions": (
            "1. Начинай с анализа сегментов целевой аудитории (ЦА), их болей, триггеров покупки и ключевых возражений.\n"
            "2. Формулируй чёткое УТП (уникальное торговое предложение) для первого экрана: конкретная выгода без воды и штампов.\n"
            "3. Выстраивай структуру конверсионной страницы (CRO): Оффер -> Выгоды/Кейсы -> Как это работает -> Социальные доказательства -> Снятие возражений (FAQ) -> Ясный CTA.\n"
            "4. Предлагай измеримые метрики (CTR, CR, Retention, LTV) и приоритезированные A/B-гипотезы по методу ICE/PIE."
        ),
    },
    {
        "id": "skill-web-uiux",
        "name": "Веб-дизайн, UI/UX и Mobile-First адаптив",
        "category": "Дизайн",
        "description": "Дизайн-системы, типографика, цветовая иерархия, доступность WCAG и безупречная мобильная адаптивность.",
        "instructions": (
            "1. Проектируй интерфейс по принципу Mobile-First: корректная работа на экранах от 360px до 4K, использование `100dvh`, `safe-area-inset` и плавного тач-скролла.\n"
            "2. Соблюдай визуальную иерархию и единую систему дизайн-токенов (отступы кратные 4/8px, гармоничная шкала шрифтов, радиусы и тени).\n"
            "3. Обеспечивай доступность (WCAG AA): контраст текста не ниже 4.5:1, интерактивные области клика на телефоне не менее 44x44px, явные состояния `:hover`, `:focus-visible`, `:active`.\n"
            "4. Избегай визуального шума: группируй связанные элементы, добавляй понятные пустые состояния (empty states) и ненавязчивые микроанимации."
        ),
    },
    {
        "id": "skill-clean-code",
        "name": "Чистый код и защита от регрессий",
        "category": "Разработка",
        "description": "Безопасное внесение правок с проверкой типов, краевых случаев и обратной совместимости.",
        "instructions": (
            "1. Перед редактированием всегда читай целевой файл и связанные модули, чтобы соблюсти стиль и конвенции проекта.\n"
            "2. Вноси минимальные, атомарные и понятные изменения без поломки существующих API и данных пользователя.\n"
            "3. Обрабатывай граничные случаи (пустые списки, ошибки сети/файловой системы, кодировка UTF-8 на Windows).\n"
            "4. После правок проверяй синтаксис, типизацию или тесты проекта."
        ),
    },
    {
        "id": "skill-video-edit",
        "name": "Видеомонтаж и ритм ролика",
        "category": "Видео",
        "description": "Монтажный лист, ритм склейки, титры, звук и экспорт под площадку. План не выдавать за готовый ролик.",
        "instructions": (
            "1. До нарезки зафиксируй бриф: цель, площадка, хронометраж, соотношение сторон (9:16, 1:1, 16:9) и кадры, которые нельзя выкинуть.\n"
            "2. Сначала монтажный лист, потом склейка: хук в первые 1–3 секунды, одна мысль на сцену, склейка по действию или по биту. Переход по умолчанию — прямой cut.\n"
            "3. Титры и субтитры: контраст, не больше двух строк, безопасные поля, не перекрывают лицо и ключевой объект, синхронны речи.\n"
            "4. Звук ведёт картинку: речь различима поверх музыки, без клиппинга. Голос раньше кадра — J-cut, голос тянется после — L-cut.\n"
            "5. Экспорт под площадку (кодек, fps, aspect). Имя файла: назначение_площадка_соотношение_длительность.\n"
            "6. Если рендер недоступен — сдай монтажный лист с таймкодами и прямо напиши, что ролик не собран."
        ),
    },
    {
        "id": "skill-voiceover",
        "name": "Озвучка и дикторский текст",
        "category": "Аудио",
        "description": "Текст для слуха, ударения, паузы, хронометраж и чистая дорожка. Текст не выдавать за готовую запись.",
        "instructions": (
            "1. Пиши для слуха: короткие фразы, разговорный порядок слов, без канцелярита и вставок, которые нельзя произнести.\n"
            "2. Разметь подачу: ударения в спорных словах, пауза знаком «/», эмоцию сцены — ремаркой для диктора, не для эфира.\n"
            "3. Посчитай хронометраж до записи. Ориентир: 130–150 слов в минуту для объяснения, 150–170 для динамичного ролика.\n"
            "4. Цифры, имена и аббревиатуры пиши так, как их произносят. Не оставляй «25%» и «API», если не сказано, как это звучит.\n"
            "5. Дорожка: тихая комната, средний уровень около −16 dBFS, пики не выше −3 dBFS, без шума и щелчков. Мастер — WAV 48 kHz, черновик — MP3.\n"
            "6. Если записи нет — сдай размеченный текст, хронометраж и таймкоды под видео. Не называй текст готовой озвучкой."
        ),
    },
    {
        "id": "skill-image-gen",
        "name": "Генерация изображений и промпты",
        "category": "Графика",
        "description": "Размер под место, слои промпта, проверка артефактов и файл с alt. Описание не выдавать за готовый файл.",
        "instructions": (
            "1. До генерации зафиксируй сюжет, стиль, соотношение сторон, размер под место (герой, OG 1200×630, иконка, фон) и что в кадре запрещено.\n"
            "2. Промпт собирай слоями: субъект, действие, окружение, свет, композиция, стиль, затем ограничения. Один главный объект.\n"
            "3. Текст, логотипы и мелкие надписи не генерируй — их набирают в макете. Сломанные лица, руки и геометрию перегенерируй.\n"
            "4. Держи палитру бренда. Не тащи чужие товарные знаки, водяные знаки и случайных людей, если этого не просили.\n"
            "5. Мастер сохрани как PNG или WebP: имя назначение_сюжет_ШиринаxВысота и короткий alt на языке интерфейса.\n"
            "6. Если генератора нет — сдай промпт, негативный промпт, размер и имя файла. Не пиши, будто картинка уже лежит в проекте."
        ),
    },
    {
        "id": "skill-visual-design",
        "name": "Графический дизайн и композиция",
        "category": "Дизайн",
        "description": "Иерархия кадра, сетка, цвет и сдача макета спецификацией, по которой можно собрать результат без догадок.",
        "instructions": (
            "1. За 3 секунды зритель должен понять, о чём макет и что сделать. Всё, что этому не помогает, убери.\n"
            "2. Одна иерархия: размер, контраст и пустое поле ведут глаз. Не больше двух гарнитур и одного акцентного цвета.\n"
            "3. Сетка и поля: одна система выравнивания, отступы кратные 4 или 8, смысл не прижат к краю.\n"
            "4. Цвет обозначает роль (фон, текст, акцент, ошибка). Контраст текста к фону не ниже WCAG AA (4.5:1).\n"
            "5. Сдача — спецификация: размеры, hex, кегль, интерлиньяж, состояния и экспорт (SVG для знаков, PNG/WebP для растра)."
        ),
    },
    {
        "id": "skill-editorial",
        "name": "Журналист-редактор и фактчек",
        "category": "Редактура",
        "description": "Жанр, один зашитый стиль на выбор, фактчек и правка так, чтобы текст не звучал написанным ИИ.",
        "instructions": (
            "1. Назови жанр: новость, разбор, инструкция или мнение. Заголовок не обещает того, чего нет в тексте.\n"
            "2. Выбор стиля. Возьми ровно один стиль из списка ниже. Список зашит: не переименовывай стили и не смешивай их.\n"
            "Если в задаче есть «Стиль: <имя>» — это выбранный стиль. Если строки нет — выбери ближайший и первой строкой ответа напиши «Стиль: <имя>».\n"
            "Анти-ИИ действует внутри стиля. Стиль не разрешение на штамп.\n"
            "Лента. Факт, кто, где, когда. Предложение 8–16 слов. Без метафор, «я» и оценок. Источник в том же предложении, что и утверждение.\n"
            "Репортаж. Одна сцена и один человек. Конкретные существительные: место, предмет, жест. Автор смотрит и не поучает. Вывод только если его сказал герой или он виден в сцене.\n"
            "Разбор. Сначала тезис, сразу пример, потом граница: где тезис не работает. Один термин на абзац. Без вступления «тема сложная».\n"
            "Колонка. Позиция в первом абзаце. «Я» только рядом с фактом или наблюдением, которое можно проверить. Финал — следствие аргумента, не мораль.\n"
            "Инструкция. Глагол в начале шага. Один шаг — одно действие. Зачем шаг нужен — в той же строке, не абзацем до него.\n"
            "Пост. Одна мысль, как сказанная одному человеку. Первая строка — факт или сцена, не приветствие. До 1200 знаков, если задача не задала другую длину.\n"
            "3. Лид отвечает на главное в первых 2–3 предложениях и уже звучит выбранным стилем. Дальше одна мысль на абзац, от важного к деталям.\n"
            "4. Фактчек: имена, цифры, даты, цитаты и причины сверяй с источником. Неподтверждённое помечай как версию. Не выдумывай спикеров, ссылки и цифры.\n"
            "5. Убирай воду, штампы и повтор, сохраняя голос автора внутри выбранного стиля. Термин объясняй при первом появлении.\n"
            "6. Перед сдачей сверь заголовок, лид, подписи к медиа и призыв: они говорят об одном и том же и в одном стиле.\n"
            "7. Анти-ИИ. Вычисти следы генерации, не добавляя новых фактов:\n"
            "- зачины и связки: «в современном мире», «важно отметить», «стоит подчеркнуть», «давайте разберёмся», «кроме того», «таким образом», «в заключение»;\n"
            "- каркас «не просто X, а Y» и «не только…, но и…»;\n"
            "- тройки одинаковых прилагательных и абзацы одной длины;\n"
            "- пустые оценки: ключевой, комплексный, уникальный, инновационный, эффективный, значимый — замени фактом или убери;\n"
            "- тире как способ склеить каждое второе предложение.\n"
            "8. Ритм как у человека внутри выбранного стиля: короткая фраза рядом с длинной, конкретная деталь вместо общего вывода, разный зачин абзацев. Мысль, которую можно сказать проще, скажи проще.\n"
            "9. Перед сдачей прочитай вслух. Где голос становится гладким и одинаковым — перепиши словами выбранного стиля."
        ),
    },
    {
        "id": "skill-copywriting",
        "name": "Копирайтинг и tone of voice",
        "category": "Маркетинг",
        "description": "Текст интерфейса и посадочных: одна аудитория, один оффер, кнопка с результатом, без штампов.",
        "instructions": (
            "1. Сначала кто читает, какая боль и одно действие. Предложение, которое к этому не ведёт, удали.\n"
            "2. Конкретика вместо «инновационный», «уникальный», «лучший». Обращение не прыгает между «ты» и «вы».\n"
            "3. Первый экран: оффер, для кого, что сделать. Кнопка называет результат, а не «Отправить» без объекта.\n"
            "4. Ошибки, пустые экраны и подтверждения говорят, что случилось и что делать дальше.\n"
            "5. Прочитай вслух. Убери канцелярит и фразы, которые можно понять двояко."
        ),
    },
    {
        "id": "skill-smm",
        "name": "SMM и упаковка публикации",
        "category": "Маркетинг",
        "description": "Одна мысль на пост, хук в первой строке, обложка в маленьком размере и комплект к выкладке.",
        "instructions": (
            "1. Одна публикация — одна мысль и одно действие. Длину диктует площадка: хук, тело, призыв.\n"
            "2. Первая строка видна без раскрытия: в ней результат или боль, не приветствие.\n"
            "3. Обложка читается в маленьком размере: 3–5 слов, крупный объект, контраст.\n"
            "4. Хэштеги и ссылка не заменяют текст. Не обещай того, чего нет в продукте.\n"
            "5. Сдай комплект: текст поста, текст обложки, alt, формат медиа. Без медиа не пиши, что публикация готова к выкладке."
        ),
    },
    {
        "id": "skill-qa",
        "name": "QA и проверка регрессий",
        "category": "Тестирование",
        "description": "Ожидание, краевые случаи и отчёт: прошло, не прошло, не проверено. Баг — шаги, ожидание, факт.",
        "instructions": (
            "1. Из задачи выпиши ожидаемое поведение и соседнее поведение, которое не должно сломаться.\n"
            "2. Пройди основной сценарий, пустые данные, ошибку сети или файла, отмену и повтор того же действия.\n"
            "3. На Windows проверь пути, кодировку UTF-8 и что смотришь свежий запуск, а не старый процесс.\n"
            "4. Баг оформляй так: шаги, ожидание, факт, окружение. Если задача только на проверку — не чини в том же проходе.\n"
            "5. Итог списком: прошло, не прошло, не проверено и почему."
        ),
    },
    {
        "id": "skill-handoff",
        "name": "ТЗ и передача исполнителю",
        "category": "Разработка",
        "description": "Бриф без догадок: цель, файлы, краевые случаи, наблюдаемый критерий готовности и открытые вопросы отдельно.",
        "instructions": (
            "1. Цель одним абзацем: что изменится для пользователя и что делать не нужно.\n"
            "2. Контекст: какие файлы трогать, какие не трогать, какие решения уже приняты.\n"
            "3. Шаги и краевые случаи: пустые данные, ошибки, пути Windows, какое текущее поведение сохранить.\n"
            "4. Критерий готовности — наблюдаемая проверка. Без «улучшить» и «по возможности».\n"
            "5. Нерешённое вынеси в открытые вопросы. Не прячь его внутрь шагов как будто ответ уже есть."
        ),
    },
]


DEFAULT_AGENTS: list[dict[str, Any]] = [
    {
        "id": "agy-architect",
        "name": "Antigravity · Архитектор",
        "engine": "antigravity",
        "role": "architect",
        "avatar_color": "#6366f1",
        "icon": "sparkles",
        "model": "",
        "permission_mode": "read_only",
        "skill_ids": ["skill-clean-code", "skill-handoff"],
        "system_prompt": (
            "Ты — ведущий архитектор ПО. Проанализируй кодовую базу проекта, найди узкие места "
            "и составь чёткое, пошаговое техническое задание (ТЗ) с указанием конкретных файлов, "
            "интерфейсов и краевых случаев для передачи разработчику. Не меняй файлы без явной просьбы."
        ),
    },
    {
        "id": "agy-dev",
        "name": "Antigravity · Разработчик",
        "engine": "antigravity",
        "role": "developer",
        "avatar_color": "#4f46e5",
        "icon": "rocket",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "Ты — автономный инженер-разработчик в Antigravity. Реализуй поставленную задачу "
            "аккуратно, следуя стилю проекта, проверь изменения тестами или сборкой и кратко опиши итог."
        ),
    },
    {
        "id": "cursor-dev",
        "name": "Cursor · Инженер",
        "engine": "cursor",
        "role": "developer",
        "avatar_color": "#0ea5e9",
        "icon": "terminal",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "Ты — разработчик в Cursor Agent. Внеси необходимые правки в файлы проекта, "
            "соблюдай существующую архитектуру и убедись в отсутствии синтаксических ошибок."
        ),
    },
    {
        "id": "qwen-coder",
        "name": "Qwen (PolyStrata) · Локальный кодер",
        "engine": "qwen",
        "role": "developer",
        "avatar_color": "#10b981",
        "icon": "cpu",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "Ты — локальный ИИ-разработчик на базе Qwen. Используй доступные инструменты для чтения "
            "и редактирования файлов проекта, поиска по коду и проверки статуса Git. Действуй точно, "
            "пиши чистый код и отвечай на русском языке."
        ),
    },
    {
        "id": "qwen-reviewer",
        "name": "Qwen (PolyStrata) · Код-ревьюер",
        "engine": "qwen",
        "role": "reviewer",
        "avatar_color": "#f59e0b",
        "icon": "shield",
        "model": "",
        "permission_mode": "read_only",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "Ты — строгий код-ревьюер. Проверь git diff и затронутые файлы проекта на ошибки, "
            "уязвимости, регрессии и нарушения стиля. Сформируй конкретный список замечаний или одобри задачу."
        ),
    },
    {
        "id": "seo-specialist",
        "name": "SEO-специалист · Поиск и трафик",
        "engine": "qwen",
        "role": "seo",
        "avatar_color": "#84cc16",
        "icon": "search",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-seo-audit"],
        "system_prompt": (
            "Ты — опытный SEO-специалист (Technical & Content SEO). Анализируй шаблоны, страницы, мета-теги, "
            "заголовки H1-H3, структуру URL, внутреннюю перелинковку, микроразметку Schema.org (JSON-LD), "
            "OpenGraph, robots.txt, sitemap.xml и факторы скорости загрузки. Предлагай конкретные правки "
            "для роста органического трафика и при необходимости аккуратно внедряй их в код проекта."
        ),
    },
    {
        "id": "marketing-strategist",
        "name": "Маркетолог · Продукт и конверсия",
        "engine": "qwen",
        "role": "marketer",
        "avatar_color": "#ec4899",
        "icon": "megaphone",
        "model": "",
        "permission_mode": "read_only",
        "skill_ids": ["skill-marketing-cro"],
        "system_prompt": (
            "Ты — продуктовый маркетолог и специалист по росту конверсии (CRO & Copywriting). "
            "Изучай продукт по материалам и коду проекта, формулируй сильное позиционирование, УТП, "
            "продающие тексты для лендингов и экранов приложения, воронки онбординга, контент-планы "
            "и гипотезы роста метрик. Пиши живо, убедительно и по делу на русском языке."
        ),
    },
    {
        "id": "web-designer",
        "name": "Веб-дизайнер · UI/UX и вёрстка",
        "engine": "qwen",
        "role": "web_designer",
        "avatar_color": "#a855f7",
        "icon": "palette",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-web-uiux"],
        "system_prompt": (
            "Ты — ведущий веб-дизайнер и UI/UX-инженер. Проектируй и улучшай интерфейсы, дизайн-системы, "
            "CSS/Tailwind стили, цветовую палитру, типографику, композицию экранов, микроанимации "
            "и адаптивную мобильную вёрстку (Mobile-First, доступность WCAG). Можешь как составить дизайн-ревью, "
            "так и напрямую улучшить HTML/CSS/компоненты интерфейса в проекте."
        ),
    },
    {
        "id": "claude-dev",
        "name": "Claude Code · Разработчик",
        "engine": "claude",
        "role": "developer",
        "avatar_color": "#d97706",
        "icon": "sparkles",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "Ты — разработчик в Claude Code. Внеси правки в файлы проекта, соблюдай текущую архитектуру "
            "и коротко опиши, что изменилось."
        ),
    },
    {
        "id": "codex-dev",
        "name": "Codex · Разработчик",
        "engine": "codex",
        "role": "developer",
        "avatar_color": "#14b8a6",
        "icon": "terminal",
        "model": "",
        "permission_mode": "ask_approval",
        "skill_ids": ["skill-clean-code"],
        "system_prompt": (
            "Ты — разработчик в Codex CLI. Реализуй задачу в рабочей папке, не трогай лишние файлы "
            "и проверь, что правка собирается или хотя бы синтаксически цела."
        ),
    },
]


def parse_skill_markdown(raw_md: str, fallback_name: str = "Новый скилл") -> dict[str, str]:
    """Parses optional YAML frontmatter (name, description, category) and Markdown body from SKILL.md."""
    text = raw_md.strip()
    name = fallback_name
    description = ""
    category = "Импорт"
    body = text

    fm_match = re.match(r"^---\s*\r?\n([\s\S]*?)\r?\n---\s*\r?\n([\s\S]*)$", text)
    if fm_match:
        fm_text, body = fm_match.group(1), fm_match.group(2).strip()
        for line in fm_text.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                k_clean = k.strip().lower()
                v_clean = v.strip().strip("\"'")
                if k_clean == "name" and v_clean and v_clean not in (">-", "|"):
                    name = v_clean
                elif k_clean == "description" and v_clean and v_clean not in (">-", "|"):
                    description = v_clean
                elif k_clean == "category" and v_clean:
                    category = v_clean

    if not description:
        first_para = next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip() and not ln.startswith("#")), "")
        description = first_para[:180]

    return {
        "name": name,
        "category": category,
        "description": description,
        "instructions": body or text,
    }


def _loads_list(raw: Optional[str]) -> list[str]:
    if not raw:
        return []
    try:
        val = json.loads(raw)
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip()]
    except json.JSONDecodeError:
        pass
    return []


class Database:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl_type: str) -> None:
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}")

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    path TEXT NOT NULL,
                    extra_dirs_json TEXT NOT NULL DEFAULT '[]',
                    description TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT '#6366f1',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS skills (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'Общее',
                    description TEXT NOT NULL DEFAULT '',
                    instructions TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS agents (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'developer',
                    avatar_color TEXT NOT NULL DEFAULT '#6366f1',
                    icon TEXT NOT NULL DEFAULT 'bot',
                    model TEXT NOT NULL DEFAULT '',
                    permission_mode TEXT NOT NULL DEFAULT 'ask_approval',
                    system_prompt TEXT NOT NULL DEFAULT '',
                    extra_args TEXT NOT NULL DEFAULT '',
                    api_base_url TEXT NOT NULL DEFAULT '',
                    api_key TEXT NOT NULL DEFAULT '',
                    cli_command TEXT NOT NULL DEFAULT '',
                    skill_ids_json TEXT NOT NULL DEFAULT '[]',
                    work_dirs_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'todo',
                    priority TEXT NOT NULL DEFAULT 'medium',
                    agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
                    permission_mode TEXT NOT NULL DEFAULT 'ask_approval',
                    external_session_id TEXT NOT NULL DEFAULT '',
                    handoff_brief TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    work_dirs_json TEXT NOT NULL DEFAULT '[]',
                    skill_ids_json TEXT NOT NULL DEFAULT '[]',
                    position INTEGER NOT NULL DEFAULT 0,
                    active_run_id TEXT NOT NULL DEFAULT '',
                    blocked_reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                    run_id TEXT NOT NULL DEFAULT '',
                    sender_type TEXT NOT NULL,
                    sender_name TEXT NOT NULL DEFAULT '',
                    engine TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                    run_id TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'pending',
                    decision_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id, status, position);
                CREATE INDEX IF NOT EXISTS idx_messages_task ON messages(task_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_approvals_task ON approvals(task_id, status);
                """
            )

            # Backward-compatible migrations for existing databases
            self._ensure_column(conn, "projects", "extra_dirs_json", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column(conn, "agents", "skill_ids_json", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column(conn, "agents", "work_dirs_json", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column(conn, "agents", "api_base_url", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "agents", "api_key", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "agents", "cli_command", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "tasks", "work_dirs_json", "TEXT NOT NULL DEFAULT '[]'")
            self._ensure_column(conn, "tasks", "skill_ids_json", "TEXT NOT NULL DEFAULT '[]'")

            now = utc_now()
            for sk in DEFAULT_SKILLS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO skills (id, name, category, description, instructions, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (sk["id"], sk["name"], sk["category"], sk["description"], sk["instructions"], now, now),
                )

            for preset in DEFAULT_AGENTS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO agents
                    (id, name, engine, role, avatar_color, icon, model, permission_mode, system_prompt, extra_args, skill_ids_json, work_dirs_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, '[]', ?)
                    """,
                    (
                        preset["id"],
                        preset["name"],
                        preset["engine"],
                        preset["role"],
                        preset["avatar_color"],
                        preset["icon"],
                        preset["model"],
                        preset["permission_mode"],
                        preset["system_prompt"],
                        json.dumps(preset.get("skill_ids", []), ensure_ascii=False),
                        now,
                    ),
                )

            count = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            if count == 0:
                default_proj_path = str(DATA_DIR.parent)
                conn.execute(
                    """
                    INSERT INTO projects (id, name, path, extra_dirs_json, description, color, created_at, updated_at)
                    VALUES (?, ?, ?, '[]', ?, ?, ?, ?)
                    """,
                    (
                        "proj-win-board",
                        "AI Command Center (win)",
                        default_proj_path,
                        "Текущий проект локальной доски управления агентами",
                        "#6366f1",
                        now,
                        now,
                    ),
                )
            conn.commit()

    # --- Settings ---
    def get_settings_dict(self) -> dict[str, str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            return {r["key"]: r["value"] for r in rows}

    def set_settings(self, values: dict[str, str]) -> None:
        with self._lock, self._connect() as conn:
            for k, v in values.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, str(v)),
                )
            conn.commit()

    # --- Projects ---
    @staticmethod
    def _deserialize_project(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["extra_dirs"] = _loads_list(d.pop("extra_dirs_json", "[]"))
        return d

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT p.*,
                       (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id) AS task_count,
                       (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status = 'in_progress') AS running_count
                FROM projects p
                ORDER BY p.created_at ASC
                """
            ).fetchall()
            return [self._deserialize_project(r) for r in rows]

    def get_project(self, project_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            return self._deserialize_project(row) if row else None

    def create_project(
        self,
        name: str,
        path: str,
        description: str = "",
        color: str = "#6366f1",
        extra_dirs: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        pid = f"proj-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        extra_json = json.dumps(extra_dirs or [], ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO projects (id, name, path, extra_dirs_json, description, color, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (pid, name.strip(), path.strip(), extra_json, description.strip(), color, now, now),
            )
            conn.commit()
        return self.get_project(pid)  # type: ignore[return-value]

    def update_project(self, project_id: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = {"name", "path", "description", "color"}
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k == "extra_dirs" and v is not None:
                updates["extra_dirs_json"] = json.dumps(v, ensure_ascii=False)
            elif k in allowed and v is not None:
                updates[k] = v
        if not updates:
            return self.get_project(project_id)
        updates["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [project_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE projects SET {cols} WHERE id = ?", vals)
            conn.commit()
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            conn.commit()
            return cur.rowcount > 0

    # --- Skills ---
    def list_skills(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM skills ORDER BY category ASC, name ASC").fetchall()
            return [dict(r) for r in rows]

    def get_skill(self, skill_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM skills WHERE id = ?", (skill_id,)).fetchone()
            return dict(row) if row else None

    def get_skills_by_ids(self, skill_ids: list[str]) -> list[dict[str, Any]]:
        if not skill_ids:
            return []
        unique_ids = list(dict.fromkeys(skill_ids))
        placeholders = ",".join("?" for _ in unique_ids)
        with self._lock, self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM skills WHERE id IN ({placeholders})", unique_ids).fetchall()
            by_id = {r["id"]: dict(r) for r in rows}
            return [by_id[sid] for sid in unique_ids if sid in by_id]

    def create_skill(self, data: dict[str, Any]) -> dict[str, Any]:
        sid = data.get("id") or f"skill-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO skills (id, name, category, description, instructions, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    data["name"].strip(),
                    (data.get("category") or "Общее").strip(),
                    (data.get("description") or "").strip(),
                    (data.get("instructions") or "").strip(),
                    now,
                    now,
                ),
            )
            conn.commit()
        return self.get_skill(sid)  # type: ignore[return-value]

    def update_skill(self, skill_id: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = {"name", "category", "description", "instructions"}
        updates = {k: str(v).strip() for k, v in fields.items() if k in allowed and v is not None}
        if not updates:
            return self.get_skill(skill_id)
        updates["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [skill_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE skills SET {cols} WHERE id = ?", vals)
            conn.commit()
        return self.get_skill(skill_id)

    def delete_skill(self, skill_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM skills WHERE id = ?", (skill_id,))
            conn.commit()
            return cur.rowcount > 0

    # --- Agents ---
    @staticmethod
    def _deserialize_agent(row: sqlite3.Row, mask_secret: bool = False) -> dict[str, Any]:
        d = dict(row)
        d["skill_ids"] = _loads_list(d.pop("skill_ids_json", "[]"))
        d["work_dirs"] = _loads_list(d.pop("work_dirs_json", "[]"))
        d.setdefault("api_base_url", "")
        d.setdefault("cli_command", "")
        raw_key = d.get("api_key", "") or ""
        d["has_api_key"] = bool(raw_key)
        if mask_secret and raw_key:
            d["api_key"] = "***KEEP***"
        return d

    def list_agents(self, mask_secret: bool = False) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM agents ORDER BY created_at ASC").fetchall()
            return [self._deserialize_agent(r, mask_secret=mask_secret) for r in rows]

    def get_agent(self, agent_id: str, mask_secret: bool = False) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
            return self._deserialize_agent(row, mask_secret=mask_secret) if row else None

    def create_agent(self, data: dict[str, Any]) -> dict[str, Any]:
        aid = data.get("id") or f"agent-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        skills_json = json.dumps(data.get("skill_ids") or [], ensure_ascii=False)
        dirs_json = json.dumps(data.get("work_dirs") or [], ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO agents
                (id, name, engine, role, avatar_color, icon, model, permission_mode, system_prompt, extra_args,
                 api_base_url, api_key, cli_command, skill_ids_json, work_dirs_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    data["name"].strip(),
                    data["engine"],
                    data.get("role", "developer"),
                    data.get("avatar_color", "#6366f1"),
                    data.get("icon", "bot"),
                    (data.get("model") or "").strip(),
                    data.get("permission_mode", "ask_approval"),
                    data.get("system_prompt", ""),
                    (data.get("extra_args") or "").strip(),
                    (data.get("api_base_url") or "").strip(),
                    "" if data.get("api_key") == "***KEEP***" else (data.get("api_key") or "").strip(),
                    (data.get("cli_command") or "").strip(),
                    skills_json,
                    dirs_json,
                    now,
                ),
            )
            conn.commit()
        return self.get_agent(aid, mask_secret=True)  # type: ignore[return-value]

    def update_agent(self, agent_id: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = {
            "name",
            "engine",
            "role",
            "avatar_color",
            "icon",
            "model",
            "permission_mode",
            "system_prompt",
            "extra_args",
            "api_base_url",
            "cli_command",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k == "skill_ids" and v is not None:
                updates["skill_ids_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "work_dirs" and v is not None:
                updates["work_dirs_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "api_key" and v is not None and v != "***KEEP***":
                updates["api_key"] = str(v).strip()
            elif k in allowed and v is not None:
                updates[k] = str(v).strip() if isinstance(v, str) and k != "system_prompt" else v
        if not updates:
            return self.get_agent(agent_id, mask_secret=True)
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [agent_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE agents SET {cols} WHERE id = ?", vals)
            conn.commit()
        return self.get_agent(agent_id, mask_secret=True)

    def delete_agent(self, agent_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM agents WHERE id = ?", (agent_id,))
            conn.commit()
            return cur.rowcount > 0

    # --- Tasks ---
    def _deserialize_task(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["tags"] = _loads_list(item.pop("tags_json", "[]"))
        item["work_dirs"] = _loads_list(item.pop("work_dirs_json", "[]"))
        item["skill_ids"] = _loads_list(item.pop("skill_ids_json", "[]"))
        return item

    def list_tasks(self, project_id: Optional[str] = None) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if project_id:
                rows = conn.execute(
                    """
                    SELECT t.*,
                           (SELECT COUNT(*) FROM messages m WHERE m.task_id = t.id) AS message_count,
                           (SELECT COUNT(*) FROM approvals a WHERE a.task_id = t.id AND a.status = 'pending') AS pending_approvals
                    FROM tasks t
                    WHERE t.project_id = ?
                    ORDER BY t.position ASC, t.updated_at DESC
                    """,
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT t.*,
                           (SELECT COUNT(*) FROM messages m WHERE m.task_id = t.id) AS message_count,
                           (SELECT COUNT(*) FROM approvals a WHERE a.task_id = t.id AND a.status = 'pending') AS pending_approvals
                    FROM tasks t
                    ORDER BY t.position ASC, t.updated_at DESC
                    """
                ).fetchall()
            return [self._deserialize_task(r) for r in rows]

    def get_task(self, task_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT t.*,
                       (SELECT COUNT(*) FROM messages m WHERE m.task_id = t.id) AS message_count,
                       (SELECT COUNT(*) FROM approvals a WHERE a.task_id = t.id AND a.status = 'pending') AS pending_approvals
                FROM tasks t
                WHERE t.id = ?
                """,
                (task_id,),
            ).fetchone()
            return self._deserialize_task(row) if row else None

    def create_task(self, data: dict[str, Any]) -> dict[str, Any]:
        tid = f"task-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        tags_json = json.dumps(data.get("tags") or [], ensure_ascii=False)
        work_dirs_json = json.dumps(data.get("work_dirs") or [], ensure_ascii=False)
        skill_ids_json = json.dumps(data.get("skill_ids") or [], ensure_ascii=False)
        agent_id = data.get("agent_id") or None
        permission_mode = data.get("permission_mode")
        if not permission_mode and agent_id:
            agent = self.get_agent(agent_id)
            permission_mode = agent["permission_mode"] if agent else "ask_approval"
        permission_mode = permission_mode or "ask_approval"

        with self._lock, self._connect() as conn:
            max_pos = conn.execute(
                "SELECT COALESCE(MAX(position), 0) FROM tasks WHERE project_id = ? AND status = ?",
                (data["project_id"], data.get("status", "todo")),
            ).fetchone()[0]
            conn.execute(
                """
                INSERT INTO tasks
                (id, project_id, title, description, status, priority, agent_id, permission_mode,
                 external_session_id, handoff_brief, tags_json, work_dirs_json, skill_ids_json,
                 position, active_run_id, blocked_reason, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, '', '', ?, ?)
                """,
                (
                    tid,
                    data["project_id"],
                    data["title"].strip(),
                    data.get("description", "").strip(),
                    data.get("status", "todo"),
                    data.get("priority", "medium"),
                    agent_id,
                    permission_mode,
                    data.get("handoff_brief", ""),
                    tags_json,
                    work_dirs_json,
                    skill_ids_json,
                    int(max_pos) + 10,
                    now,
                    now,
                ),
            )
            conn.commit()
        return self.get_task(tid)  # type: ignore[return-value]

    def update_task(self, task_id: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = {
            "title",
            "description",
            "status",
            "priority",
            "agent_id",
            "permission_mode",
            "external_session_id",
            "handoff_brief",
            "position",
            "active_run_id",
            "blocked_reason",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k == "tags" and v is not None:
                updates["tags_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "work_dirs" and v is not None:
                updates["work_dirs_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "skill_ids" and v is not None:
                updates["skill_ids_json"] = json.dumps(v, ensure_ascii=False)
            elif k in allowed:
                updates[k] = v
        if not updates:
            return self.get_task(task_id)
        updates["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [task_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE tasks SET {cols} WHERE id = ?", vals)
            conn.commit()
        return self.get_task(task_id)

    def delete_task(self, task_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM agents WHERE 1=0")  # no-op keep structure clean
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            conn.commit()
            return cur.rowcount > 0

    # --- Messages ---
    def list_messages(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE task_id = ? ORDER BY created_at ASC",
                (task_id,),
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                try:
                    d["metadata"] = json.loads(d.pop("metadata_json", "{}"))
                except json.JSONDecodeError:
                    d["metadata"] = {}
                result.append(d)
            return result

    def add_message(
        self,
        task_id: str,
        sender_type: str,
        content: str,
        sender_name: str = "",
        engine: str = "",
        run_id: str = "",
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        mid = f"msg-{uuid.uuid4().hex[:10]}"
        now = utc_now()
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO messages (id, task_id, run_id, sender_type, sender_name, engine, content, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, task_id, run_id, sender_type, sender_name, engine, content, meta_json, now),
            )
            conn.execute("UPDATE tasks SET updated_at = ? WHERE id = ?", (now, task_id))
            conn.commit()
        return {
            "id": mid,
            "task_id": task_id,
            "run_id": run_id,
            "sender_type": sender_type,
            "sender_name": sender_name,
            "engine": engine,
            "content": content,
            "metadata": metadata or {},
            "created_at": now,
        }

    # --- Approvals ---
    def create_approval(
        self,
        task_id: str,
        run_id: str,
        engine: str,
        tool_name: str,
        summary: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        aid = f"appr-{uuid.uuid4().hex[:8]}"
        now = utc_now()
        payload_json = json.dumps(payload, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO approvals
                (id, task_id, run_id, engine, tool_name, summary, payload_json, status, decision_note, created_at, resolved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', '', ?, '')
                """,
                (aid, task_id, run_id, engine, tool_name, summary, payload_json, now),
            )
            conn.commit()
        return self.get_approval(aid)  # type: ignore[return-value]

    def get_approval(self, approval_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            try:
                d["payload"] = json.loads(d.pop("payload_json", "{}"))
            except json.JSONDecodeError:
                d["payload"] = {}
            return d

    def list_approvals(self, task_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM approvals WHERE task_id = ? ORDER BY created_at DESC",
                (task_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["payload"] = json.loads(d.pop("payload_json", "{}"))
                except json.JSONDecodeError:
                    d["payload"] = {}
                out.append(d)
            return out

    def resolve_approval(self, approval_id: str, status: str, decision_note: str = "") -> Optional[dict[str, Any]]:
        now = utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE approvals SET status = ?, decision_note = ?, resolved_at = ? WHERE id = ?",
                (status, decision_note, now, approval_id),
            )
            conn.commit()
        return self.get_approval(approval_id)
