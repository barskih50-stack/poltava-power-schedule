// Вставте ваше посилання, скопійоване на Кроці 4
const SCHEDULE_URL = 'https://githubusercontent.com';

async function loadSchedule() {
  try {
    // ?t= змушує старий телефон не брати дані з кешу
    const response = await fetch(SCHEDULE_URL + '?t=' + new Date().getTime());
    const data = await response.json();
    
    console.log('Отримані дані:', data);
    // Тут виводимо дані в потрібний блок на екрані, наприклад:
    document.getElementById('schedule-block').innerText = JSON.stringify(data.queues['1.1']); 
  } catch (err) {
    document.getElementById('schedule-block').innerText = 'Не вдалося завантажити графік';
  }
}

// Завантажуємо одразу при відкритті сторінки
loadSchedule();

// Оновлюємо на екрані кожні 5 хвилин (300 000 мілісекунд)
setInterval(loadSchedule, 300000);
