function refreshIcons() {
  if (window.lucide && typeof window.lucide.createIcons === 'function') {
    window.lucide.createIcons();
  }
}

refreshIcons();

class ThemeManager {
  constructor() {
    this.themes = ['light', 'dark', 'auto'];
    this.labels = {
      light: 'Light',
      dark: 'Dark',
      auto: 'Auto'
    };
    this.theme = localStorage.getItem('chess-club-theme') || 'auto';
    this.init();
  }

  init() {
    this.applyTheme();
    this.setupToggle();
  }

  applyTheme() {
    document.documentElement.setAttribute('data-theme', this.theme);
    this.updateToggleLabel();
  }

  toggleTheme() {
    const currentIndex = this.themes.indexOf(this.theme);
    this.theme = this.themes[(currentIndex + 1) % this.themes.length];
    localStorage.setItem('chess-club-theme', this.theme);
    this.applyTheme();
  }

  updateToggleLabel() {
    const toggle = document.querySelector('.theme-toggle');
    if (!toggle) return;
    const label = this.labels[this.theme] || this.labels.auto;
    toggle.textContent = label;
    toggle.setAttribute('aria-label', `Theme: ${label}. Click to switch.`);
  }

  setupToggle() {
    const toggle = document.querySelector('.theme-toggle');
    if (toggle) {
      toggle.addEventListener('click', () => this.toggleTheme());
    }
  }
}

// Countdown Timer
class CountdownTimer {
  constructor(element, targetDate) {
    this.element = element;
    this.targetDate = new Date(targetDate);
    this.interval = null;
    this.start();
  }

  start() {
    this.update();
    this.interval = setInterval(() => this.update(), 1000);
  }

  update() {
    const now = new Date();
    const diff = this.targetDate - now;

    if (diff <= 0) {
      this.element.textContent = 'Tournament Started!';
      this.stop();
      return;
    }

    const days = Math.floor(diff / (1000 * 60 * 60 * 24));
    const hours = Math.floor((diff % (1000 * 60 * 60 * 24)) / (1000 * 60 * 60));
    const minutes = Math.floor((diff % (1000 * 60 * 60)) / (1000 * 60));
    const seconds = Math.floor((diff % (1000 * 60)) / 1000);

    let display = '';
    if (days > 0) display += `${days}d `;
    if (hours > 0 || days > 0) display += `${hours}h `;
    if (minutes > 0 || hours > 0 || days > 0) display += `${minutes}m `;
    display += `${seconds}s`;

    this.element.textContent = display;
  }

  stop() {
    if (this.interval) {
      clearInterval(this.interval);
      this.interval = null;
    }
  }
}

// Copy to Clipboard functionality
function copyToClipboard(text, button) {
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(() => {
      showCopyFeedback(button, 'Copied!');
    }).catch(() => {
      fallbackCopy(text, button);
    });
  } else {
    fallbackCopy(text, button);
  }
}

function fallbackCopy(text, button) {
  const textArea = document.createElement('textarea');
  textArea.value = text;
  textArea.style.position = 'fixed';
  textArea.style.opacity = '0';
  document.body.appendChild(textArea);

  try {
    textArea.select();
    document.execCommand('copy');
    showCopyFeedback(button, 'Copied!');
  } catch (err) {
    showCopyFeedback(button, 'Failed to copy');
  }

  document.body.removeChild(textArea);
}

function showCopyFeedback(button, message) {
  const originalText = button.textContent;
  button.textContent = message;
  button.disabled = true;

  setTimeout(() => {
    button.textContent = originalText;
    button.disabled = false;
  }, 2000);
}

// Smooth scrolling for anchor links
function setupSmoothScrolling() {
  document.querySelectorAll('a[href^="#"]').forEach(anchor => {
    anchor.addEventListener('click', function (e) {
      e.preventDefault();
      const target = document.querySelector(this.getAttribute('href'));

      if (target) {
        const headerOffset = 80;
        const elementPosition = target.getBoundingClientRect().top;
        const offsetPosition = elementPosition + window.pageYOffset - headerOffset;

        window.scrollTo({
          top: offsetPosition,
          behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
        });
      }
    });
  });
}

function setupMobileNav() {
  const navbars = document.querySelectorAll('.navbar .nav-content');
  navbars.forEach((navContent) => {
    const links = navContent.querySelector('.nav-links');
    const controls = navContent.querySelector('.nav-controls');
    if (!links || navContent.querySelector('.nav-menu-toggle')) return;

    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'nav-menu-toggle';
    button.setAttribute('aria-label', 'Toggle navigation');
    button.setAttribute('aria-expanded', 'false');
    button.textContent = 'Menu';

    if (controls) {
      controls.prepend(button);
    } else {
      navContent.appendChild(button);
    }

    button.addEventListener('click', () => {
      const isOpen = links.classList.toggle('open');
      button.setAttribute('aria-expanded', String(isOpen));
      button.textContent = isOpen ? 'Close' : 'Menu';
    });
  });
}

function setupToastMessages() {
  const messages = Array.from(document.querySelectorAll('[data-toast-message]'));
  if (!messages.length) return;

  let stack = document.querySelector('.toast-stack');
  if (!stack) {
    stack = document.createElement('div');
    stack.className = 'toast-stack';
    document.body.appendChild(stack);
  }

  messages.forEach((message) => {
    const level = message.dataset.toastLevel || 'info';
    const body = message.dataset.toastMessage || message.textContent.trim();
    const toast = document.createElement('div');
    toast.className = `app-toast ${level}`;
    toast.innerHTML = `
      <div>
        <div class="toast-title"></div>
        <div class="toast-body"></div>
      </div>
      <button class="toast-close" type="button" aria-label="Dismiss">Dismiss</button>
    `;
    toast.querySelector('.toast-title').textContent = level.charAt(0).toUpperCase() + level.slice(1);
    toast.querySelector('.toast-body').textContent = body;
    toast.querySelector('.toast-close').addEventListener('click', () => toast.remove());
    stack.appendChild(toast);
    requestAnimationFrame(() => toast.classList.add('show'));
    setTimeout(() => {
      toast.classList.remove('show');
      setTimeout(() => toast.remove(), 220);
    }, 5200);
  });
}

function renderTournaments() {
  const upcomingContainer = document.getElementById('upcoming-tournaments');
  const pastContainer = document.getElementById('past-tournaments');

  if (upcomingContainer) {
    const upcoming = sampleData.tournaments.filter(t => t.type === 'upcoming');
    upcomingContainer.innerHTML = upcoming.map(tournament => `
      <div class="card tournament-card">
        <div class="tournament-header">
          <div>
            <h3 class="tournament-title">${tournament.name}</h3>
            <div class="tournament-date">${new Date(tournament.date).toLocaleDateString('en-IN', {
      weekday: 'long',
      year: 'numeric',
      month: 'long',
      day: 'numeric'
    })}</div>
            <p class="text-muted">${tournament.format} / ${tournament.rounds} rounds</p>
          </div>
          <div class="countdown" data-target="${tournament.date}">Loading...</div>
        </div>
        <div class="flex gap-4">
          <a href="#" class="btn btn-primary btn-small">Register</a>
          <a href="#" class="btn btn-secondary btn-small">View Details</a>
        </div>
      </div>
    `).join('');

    // Initialize countdowns
    document.querySelectorAll('.countdown[data-target]').forEach(element => {
      const targetDate = element.getAttribute('data-target');
      new CountdownTimer(element, targetDate);
    });
  }

  if (pastContainer) {
    const past = sampleData.tournaments.filter(t => t.type === 'past');
    pastContainer.innerHTML = past.map(tournament => `
      <div class="card tournament-card">
        <div class="tournament-header">
          <div>
            <h3 class="tournament-title">${tournament.name}</h3>
            <div class="tournament-date">${new Date(tournament.date).toLocaleDateString('en-IN', {
      year: 'numeric',
      month: 'long',
      day: 'numeric'
    })}</div>
            <p class="text-muted">${tournament.format} / Winner: <strong>${tournament.winner}</strong></p>
          </div>
        </div>
        <div class="flex gap-4">
          <a href="#" class="btn btn-secondary btn-small">View Results</a>
          <a href="#" class="btn btn-secondary btn-small">Games Archive</a>
        </div>
      </div>
    `).join('');
  }
}

function renderNewsletters() {
  const newsletterGrid = document.querySelector('.newsletter-grid');

  if (newsletterGrid) {
    newsletterGrid.innerHTML = sampleData.newsletters.map(newsletter => `
      <div class="card newsletter-card">
        <div class="newsletter-image">
          <span>Newsletter Image</span>
        </div>
        <div class="newsletter-meta">${new Date(newsletter.date).toLocaleDateString('en-IN')} / ${newsletter.author}</div>
        <h3 class="newsletter-title">${newsletter.title}</h3>
        <p class="newsletter-excerpt">${newsletter.excerpt}</p>
        <a href="newsletter-article.html?slug=${newsletter.slug}" class="btn btn-primary btn-small">Read More</a>
      </div>
    `).join('');
  }
}

// Initialize app
document.addEventListener('DOMContentLoaded', function () {
  refreshIcons();
  const searchInput = document.getElementById("profile-search");
  const ratingFilter = document.getElementById("rating-filter");

  async function loadProfiles() {
    const container = document.getElementById("profile-results");
    const searchEl = document.getElementById("profile-search");
    const ratingEl = document.getElementById("rating-filter");
    const counter = document.getElementById("results-count");

    if (!container || !searchEl || !ratingEl) return;

    const search = searchEl.value.trim();
    const rating = ratingEl.value;
    const params = new URLSearchParams({ search, rating });

    try {
      const response = await fetch(`/api/profiles/?${params.toString()}`);
      const data = await response.json();
      const profiles = Array.isArray(data.profiles) ? data.profiles : [];
      const isTableBody = container.tagName === 'TBODY';

      container.innerHTML = "";
      if (!profiles.length) {
        if (isTableBody) {
          const row = document.createElement('tr');
          const cell = document.createElement('td');
          cell.colSpan = 4;
          cell.style.textAlign = 'center';
          cell.style.color = 'var(--text-secondary)';
          cell.style.padding = '1.5rem';
          cell.textContent = 'No members match this filter.';
          row.appendChild(cell);
          container.appendChild(row);
        } else {
          const empty = document.createElement('div');
          empty.className = 'empty-state-pro';
          empty.textContent = 'No members match this filter.';
          container.appendChild(empty);
        }
      } else {
        profiles.forEach(profile => {
          if (isTableBody) {
            const tr = document.createElement('tr');

            const tdRank = document.createElement('td');
            tdRank.className = 'mono';
            tdRank.style.color = 'var(--text-secondary)';
            tdRank.textContent = String(profile.rank).padStart(2, '0');

            const tdName = document.createElement('td');
            const nameLink = document.createElement('a');
            nameLink.href = profile.profile_url;
            nameLink.style.fontWeight = '600';
            nameLink.style.textDecoration = 'none';
            nameLink.textContent = profile.name;
            tdName.appendChild(nameLink);
            const handleSpan = document.createElement('span');
            handleSpan.className = 'mono';
            handleSpan.style.fontSize = '0.78rem';
            handleSpan.style.color = 'var(--text-secondary)';
            handleSpan.style.marginLeft = '0.5rem';
            handleSpan.textContent = `@${profile.username}`;
            tdName.appendChild(handleSpan);

            const tdLichess = document.createElement('td');
            if (profile.lichess) {
              const liLink = document.createElement('a');
              liLink.href = `https://lichess.org/@/${encodeURIComponent(profile.lichess)}`;
              liLink.target = '_blank';
              liLink.rel = 'noopener noreferrer';
              liLink.className = 'lichess-link';
              liLink.textContent = `@${profile.lichess}`;
              tdLichess.appendChild(liLink);
            } else {
              tdLichess.textContent = '—';
              tdLichess.style.color = 'var(--text-secondary)';
            }

            const tdRating = document.createElement('td');
            tdRating.className = 'num';
            tdRating.style.fontWeight = '600';
            tdRating.textContent = String(profile.rating);

            tr.appendChild(tdRank);
            tr.appendChild(tdName);
            tr.appendChild(tdLichess);
            tr.appendChild(tdRating);
            container.appendChild(tr);
          } else {
            const card = document.createElement('div');
            card.className = 'profile-card';
            const left = document.createElement('div');
            const nameWrap = document.createElement('div');
            nameWrap.className = 'profile-name';
            const a = document.createElement('a');
            a.href = profile.profile_url;
            a.textContent = profile.name;
            nameWrap.appendChild(a);
            left.appendChild(nameWrap);
            if (profile.lichess) {
              const li = document.createElement('a');
              li.href = `https://lichess.org/@/${encodeURIComponent(profile.lichess)}`;
              li.target = '_blank';
              li.rel = 'noopener noreferrer';
              li.className = 'lichess-link';
              li.textContent = `Lichess: @${profile.lichess}`;
              left.appendChild(li);
            }
            const right = document.createElement('div');
            right.className = 'profile-rating';
            right.textContent = `#${profile.rank} · ${profile.rating}`;
            card.appendChild(left);
            card.appendChild(right);
            container.appendChild(card);
          }
        });
      }

      if (counter) {
        counter.textContent = `${profiles.length} member${profiles.length === 1 ? '' : 's'}`;
      }
    } catch (err) {
      if (counter) counter.textContent = 'Unable to load members';
    }
  }

  loadProfiles();

  if (searchInput && ratingFilter) {
    searchInput.addEventListener("input", () => loadProfiles());
    ratingFilter.addEventListener("change", () => loadProfiles());
  }
  // Initialize theme manager
  const themeManager = new ThemeManager();
  setupMobileNav();
  setupToastMessages();
  setupSmoothScrolling();
  const currentPage = window.location.pathname.split('/').pop() || 'index.html';

  switch (currentPage) {
    case 'tournaments.html':
      renderTournaments();
      break;
    case 'newsletters.html':
      renderNewsletters();
      break;
  }

  document.addEventListener('click', function (e) {
    if (e.target.matches('.copy-btn, .copy-fen')) {
      const text = e.target.getAttribute('data-text') || e.target.getAttribute('data-fen');
      if (text) {
        copyToClipboard(text, e.target);
      }
    }
  });
});

class NotificationManager {
  constructor() {
    this.connect();
    this.createToastContainer();
  }

  playAlertSound() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.frequency.value = 880;
      gain.gain.value = 0.08;
      osc.start();
      osc.stop(ctx.currentTime + 0.15);
    } catch (e) {
      // audio optional
    }
  }

  connect() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}/ws/notifications/`;
    this.socket = new WebSocket(wsUrl);

    this.socket.onmessage = (e) => {
      const data = JSON.parse(e.data);
      this.handleNotification(data);
    };

    this.socket.onclose = () => {
      setTimeout(() => this.connect(), 5000);
    };
  }

  handleNotification(data) {
    if (data.type === 'new_challenge') {
      this.playAlertSound();
      this.showToast(
        `Challenge from ${data.challenger}!`,
        'Open the lobby to accept or decline',
        () => { window.location.href = '/match/lobby/'; }
      );
      this.updateChallengeBadge(1);
    } else if (data.type === 'challenge_accepted' || data.type === 'challenge_ready') {
      this.playAlertSound();
      const label = data.type === 'challenge_accepted'
        ? `Accepted by ${data.accepter}!`
        : `Match ready vs ${data.opponent}!`;
      this.showToast(label, 'Entering match...', () => {
        window.location.href = data.redirect_url;
      });
      setTimeout(() => { window.location.href = data.redirect_url; }, 800);
    }
  }

  updateChallengeBadge(count) {
    let badge = document.getElementById('challenge-badge');
    if (!badge) {
      const playLink = document.querySelector('a[href="/match/lobby/"]');
      if (!playLink) return;
      badge = document.createElement('span');
      badge.id = 'challenge-badge';
      badge.style.cssText = 'background:#A61414;color:white;border-radius:0px;padding:2px 6px;font-size:0.65rem;margin-left:4px;font-weight:700;';
      playLink.appendChild(badge);
    }
    badge.textContent = count > 0 ? count : '';
    badge.style.display = count > 0 ? 'inline' : 'none';
  }

  createToastContainer() {
    if (document.getElementById('toast-container')) return;
    const container = document.createElement('div');
    container.id = 'toast-container';
    Object.assign(container.style, {
      position: 'fixed',
      top: '80px',
      right: '20px',
      zIndex: '9999',
      display: 'flex',
      flexDirection: 'column',
      gap: '10px'
    });
    document.body.appendChild(container);

    const style = document.createElement('style');
    style.textContent = `
      .toast-msg {
        background: var(--surface);
        border: 1px solid var(--border);
        border-left: 3px solid var(--accent);
        border-radius: 0px;
        padding: 12px 16px;
        color: var(--text);
        cursor: pointer;
        opacity: 0;
        transition: opacity 150ms ease;
      }
      .toast-msg.show {
        opacity: 1;
      }
      .toast-title { font-weight: 600; color: var(--text); margin-bottom: 4px; }
      .toast-desc { font-size: 0.85rem; color: var(--text-secondary); }
    `;
    document.head.appendChild(style);
  }

  showToast(title, desc, onClick) {
    const container = document.getElementById('toast-container');
    const toast = document.createElement('div');
    toast.className = 'toast-msg';
    const titleEl = document.createElement('div');
    titleEl.className = 'toast-title';
    titleEl.textContent = title || '';
    const descEl = document.createElement('div');
    descEl.className = 'toast-desc';
    descEl.textContent = desc || '';
    toast.appendChild(titleEl);
    toast.appendChild(descEl);

    if (onClick) {
      toast.addEventListener('click', onClick);
    }

    container.appendChild(toast);
    toast.offsetHeight;
    toast.classList.add('show');

    setTimeout(() => {
      toast.classList.remove('show');
      setTimeout(() => toast.remove(), 200);
    }, 5000);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  // initialize notifications
  new NotificationManager();
});
