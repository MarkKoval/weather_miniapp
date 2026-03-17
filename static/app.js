const state = {
  currentWindow: 'next_4h',
  config: null,
};

const refs = {
  cityTitle: document.getElementById('cityTitle'),
  fetchButton: document.getElementById('fetchButton'),
  statusCard: document.getElementById('statusCard'),
  summaryCard: document.getElementById('summaryCard'),
  windCard: document.getElementById('windCard'),
  profileCard: document.getElementById('profileCard'),
  sourcesCard: document.getElementById('sourcesCard'),
  windowButtons: [...document.querySelectorAll('.window-button')],
};

function setupTelegram() {
  const tg = window.Telegram?.WebApp;
  if (!tg) return;

  tg.ready();
  tg.expand();

  const params = tg.themeParams || {};
  if (params.bg_color) document.documentElement.style.setProperty('--tg-bg', params.bg_color);
  if (params.text_color) document.documentElement.style.setProperty('--tg-text', params.text_color);
  if (params.hint_color) document.documentElement.style.setProperty('--tg-muted', params.hint_color);
  if (params.button_color) document.documentElement.style.setProperty('--tg-button', params.button_color);
  if (params.button_text_color) document.documentElement.style.setProperty('--tg-button-text', params.button_text_color);
}

async function loadConfig() {
  const response = await fetch('/api/config');
  const data = await response.json();
  state.config = data;
  refs.cityTitle.textContent = data.city;
  refs.fetchButton.textContent = data.button_text;
}

function setActiveWindow(windowKey) {
  state.currentWindow = windowKey;
  for (const button of refs.windowButtons) {
    button.classList.toggle('active', button.dataset.window === windowKey);
  }
}

function setStatus(message, mode = 'idle') {
  refs.statusCard.className = `status card ${mode}`;
  refs.statusCard.textContent = message;
}

function showCard(ref, html) {
  ref.innerHTML = html;
  ref.classList.remove('hidden');
}

function hideCards() {
  refs.summaryCard.classList.add('hidden');
  refs.windCard.classList.add('hidden');
  refs.profileCard.classList.add('hidden');
  refs.sourcesCard.classList.add('hidden');
}

function numberOrDash(value, suffix = '') {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${value}${suffix}`;
}

function directionArrow(directionDeg) {
  const safe = directionDeg ?? 0;
  return `
    <svg class="wind-compass" viewBox="0 0 160 160" aria-label="Wind direction ${safe} degrees">
      <circle cx="80" cy="80" r="70" class="compass-ring"></circle>
      <text x="80" y="20" text-anchor="middle">N</text>
      <text x="140" y="84" text-anchor="middle">E</text>
      <text x="80" y="150" text-anchor="middle">S</text>
      <text x="20" y="84" text-anchor="middle">W</text>
      <g transform="rotate(${safe} 80 80)">
        <line x1="80" y1="120" x2="80" y2="40" class="compass-arrow"></line>
        <polygon points="80,26 72,46 88,46" class="compass-arrow"></polygon>
      </g>
      <circle cx="80" cy="80" r="4" class="compass-center"></circle>
    </svg>
  `;
}

function renderSummary(data) {
  const merged = data.merged?.ground;
  if (!merged) {
    showCard(refs.summaryCard, '<h2>No merged weather available</h2>');
    return;
  }

  const warningsHtml = (data.warnings || [])
    .map((item) => `<li>${escapeHtml(item)}</li>`)
    .join('');

  showCard(
    refs.summaryCard,
    `
      <div class="card-header">
        <div>
          <div class="eyebrow">${escapeHtml(data.timeframe.label)}</div>
          <h2>${escapeHtml(data.city)}</h2>
          <p class="muted">Ground weather merged from ${data.source_counts.surface_used}/${data.source_counts.expected} sources</p>
        </div>
        <div class="weather-badge">${escapeHtml(merged.weather_label || 'Unknown')}</div>
      </div>
      <div class="stats-grid">
        <div class="stat-box">
          <div class="stat-label">Ground temp</div>
          <div class="stat-value">${numberOrDash(merged.temperature_c, ' °C')}</div>
          <div class="stat-sub">range ${numberOrDash(merged.temperature_min_c, ' °C')} → ${numberOrDash(merged.temperature_max_c, ' °C')}</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Ground wind</div>
          <div class="stat-value">${numberOrDash(merged.wind_speed_ms, ' m/s')}</div>
          <div class="stat-sub">spread ${numberOrDash(merged.wind_speed_spread_ms, ' m/s')}</div>
        </div>
        <div class="stat-box">
          <div class="stat-label">Direction</div>
          <div class="stat-value">${escapeHtml(merged.wind_direction_label || '—')}</div>
          <div class="stat-sub">${numberOrDash(merged.wind_direction_deg, '°')}</div>
        </div>
      </div>
      ${warningsHtml ? `<div class="warning-box"><strong>Warnings</strong><ul>${warningsHtml}</ul></div>` : ''}
    `
  );
}

function renderWind(data) {
  const merged = data.merged?.ground;
  if (!merged) return;

  showCard(
    refs.windCard,
    `
      <div class="card-header">
        <div>
          <div class="eyebrow">Wind image</div>
          <h2>Ground wind direction</h2>
        </div>
      </div>
      <div class="wind-layout">
        ${directionArrow(merged.wind_direction_deg)}
        <div class="wind-meta">
          <div><strong>Direction:</strong> ${escapeHtml(merged.wind_direction_label || '—')} (${numberOrDash(merged.wind_direction_deg, '°')})</div>
          <div><strong>Speed:</strong> ${numberOrDash(merged.wind_speed_ms, ' m/s')}</div>
          <div><strong>Window:</strong> ${escapeHtml(data.timeframe.label)}</div>
        </div>
      </div>
    `
  );
}

function renderProfile(data) {
  const rows = data.merged?.profile || [];
  if (!rows.length) {
    showCard(refs.profileCard, '<h2>Altitude profile</h2><p class="muted">No vertical profile data is available right now.</p>');
    return;
  }

  const tableRows = rows
    .map(
      (row) => `
        <tr>
          <td>${row.agl_m} m</td>
          <td>${numberOrDash(row.temperature_c, ' °C')}</td>
          <td>${numberOrDash(row.wind_speed_ms, ' m/s')}</td>
          <td>${escapeHtml(row.wind_direction_label || '—')} ${numberOrDash(row.wind_direction_deg, '°')}</td>
          <td>${row.source_count}</td>
        </tr>
      `
    )
    .join('');

  showCard(
    refs.profileCard,
    `
      <div class="card-header">
        <div>
          <div class="eyebrow">Vertical forecast</div>
          <h2>Temperature and wind up to 1200 m AGL</h2>
          <p class="muted">Profile merged from ${data.source_counts.profile_used} sources that expose upper-air data</p>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Altitude</th>
              <th>Temp</th>
              <th>Wind speed</th>
              <th>Wind dir</th>
              <th>Sources</th>
            </tr>
          </thead>
          <tbody>${tableRows}</tbody>
        </table>
      </div>
    `
  );
}

function renderSources(data) {
  const rows = (data.sources || [])
    .map((source) => `
      <tr>
        <td>${escapeHtml(source.label)}</td>
        <td>${numberOrDash(source.ground?.temperature_c, ' °C')}</td>
        <td>${numberOrDash(source.ground?.wind_speed_ms, ' m/s')}</td>
        <td>${escapeHtml(source.ground?.wind_direction_label || '—')}</td>
        <td>${source.has_profile ? 'yes' : 'surface only'}</td>
      </tr>
    `)
    .join('');

  showCard(
    refs.sourcesCard,
    `
      <div class="card-header">
        <div>
          <div class="eyebrow">Sources</div>
          <h2>Per-source snapshot</h2>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Source</th>
              <th>Ground temp</th>
              <th>Ground wind</th>
              <th>Dir</th>
              <th>Profile</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    `
  );
}

async function loadWeather() {
  hideCards();
  setStatus('Loading merged forecast…', 'loading');

  try {
    const response = await fetch(`/api/weather?window=${encodeURIComponent(state.currentWindow)}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();

    if (!data.merged) {
      setStatus('Could not aggregate forecast right now.', 'error');
      renderSummary(data);
      return;
    }

    setStatus(`Loaded ${data.timeframe.label.toLowerCase()} forecast from ${data.source_counts.surface_used} sources.`, 'success');
    renderSummary(data);
    renderWind(data);
    renderProfile(data);
    renderSources(data);
  } catch (error) {
    console.error(error);
    setStatus('Failed to load weather. Check your server logs or network tunnel.', 'error');
  }
}

function escapeHtml(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

refs.fetchButton.addEventListener('click', loadWeather);
for (const button of refs.windowButtons) {
  button.addEventListener('click', () => {
    setActiveWindow(button.dataset.window);
    loadWeather();
  });
}

(async function bootstrap() {
  setupTelegram();
  await loadConfig();
})();
