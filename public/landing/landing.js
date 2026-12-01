(() => {
  'use strict';

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (!reducedMotion) {
    document.documentElement.classList.add('lp-anim');
  }

  const EN = {
    'nav.features': 'Features',
    'nav.how': 'How it works',
    'nav.watches': 'Watches',
    'nav.login': 'Sign in',
    'nav.cta': 'Join the beta',
    'hero.kicker': 'Open beta · Limited spots',
    'hero.title': 'The training app that actually understands your running',
    'hero.lead': 'Trainyze models your running laps, heart rate, sleep and strength directly from raw data — without watch-locked black boxes. Get an honest race prediction, clear training load control and strength programming built for runners.',
    'hero.ctaPrimary': 'Apply for beta access',
    'hero.ctaSecondary': 'See highlights',
    'hero.trust1': '✓ Free during beta',
    'hero.trust2': '✓ Runs straight on mobile (iOS & Android)',
    'hero.trust3': '✓ 100% private',
    'phone.livePreview': 'App preview',
    'phone.sleep': 'Sleep',
    'phone.ready': 'Ready',
    'phone.status': 'Status',
    'phone.productive': 'Productive',
    'phone.stress': 'Stress',
    'phone.low': 'Low',
    'phone.rpKicker': 'RACE PREDICTOR · HALF MARATHON',
    'phone.rpDelta': '−0:20 over 4 wks',
    'phone.goalTarget': 'Goal 1:22:00',
    'phone.todaySession': 'Threshold · 4 × 2,000 m',
    'phone.todayDetail': 'Target pace 3:56–4:00/km · 90 s rest',
    'phone.loadKicker': 'TRAINING LOAD (6 WEEKS)',
    'phone.fitness': 'Fitness (CTL)',
    'phone.fatigue': 'Fatigue (ATL)',
    'phone.form': 'Form (TSB)',
    'phone.loadNote': 'Trainyze Banister TRIMP · 82% easy running last 14 d',
    'phone.easyPct': '82% easy (Z1–3)',
    'phone.hardPct': '18% threshold & intervals',
    'phone.strKicker': 'NEXT STRENGTH SESSION',
    'phone.strTitle': 'Strength B · deadlift + pull',
    'phone.strSub': '7 exercises · Heavy · Scaled to running phase',
    'phone.exDeadlift': 'Deadlift',
    'phone.exRdl': 'RDL',
    'phone.exCalf': 'Calf raise',
    'phone.exOhp': 'Overhead press',
    'phone.strAuto': 'Automatic weight progression driven by logged RIR and active niggles.',
    'phone.fitKicker': 'VO₂MAX & THRESHOLD PACE',
    'phone.tPace': 'Threshold pace',
    'phone.esKicker': 'ENDURANCE SCORE',
    'phone.esTier': 'Expert',
    'phone.esSports': 'Running 76% · Strength 14% · Cycling 10%',
    'phone.tabToday': 'Today',
    'phone.tabLoad': 'Load',
    'phone.tabStrength': 'Strength',
    'phone.tabProfile': 'Profile',
    'watches.label': 'Built for runners on any watch — connect via',
    'watches.via': '(via Strava / Intervals)',
    'hi.eyebrow': 'HIGHLIGHTS',
    'hi.title': 'Everything you need toward your next PB',
    'hi.sub': 'Instead of opaque scores from a single watch vendor, Trainyze computes transparent physiological metrics that fit together.',
    'hi.c1Title': 'Honest Race Predictor',
    'hi.c1Body': '42-day speed–HR regression on your real laps and intervals — predicting current shape across 5K, 10K, half marathon and marathon.',
    'hi.c2Title': 'Watch-independent models',
    'hi.c2Body': 'Trainyze computes its own Sleep score, CNS readiness, Stress curve, Training Load, VO₂max, Threshold pace and Endurance Score from raw data.',
    'hi.c3Title': 'Strength built for runners',
    'hi.c3Body': 'Alternating A/B sessions scaled to your running phase, with RIR-aware double progression and fast set logging at the gym.',
    'hi.c4Title': 'Load, 80/20 & Training Status',
    'hi.c4Body': 'See whether you are building fitness, peaking or strained with clear curves for Fitness (CTL), Fatigue (ATL), Form (TSB) and intensity balance.',
    'hi.c5Title': 'Sleep, HRV, niggles & nutrition',
    'hi.c5Body': 'Track sleep stages, resting HR, HRV, daily calorie burn history and active niggles that automatically adapt your strength work.',
    'hi.c6Title': 'Private, fast & ad-free',
    'hi.c6Body': 'No data brokers and no bloat. Installs straight to your home screen as a mobile web app in English or Swedish.',
    'how.eyebrow': 'BETA TESTING',
    'how.title': 'Up and running in two minutes',
    'how.s1Title': 'Request an invite',
    'how.s1Body': 'Fill in the form below with your watch or tracker. New beta testers are invited on a rolling basis starting Sunday.',
    'how.s2Title': 'Connect your watch',
    'how.s2Body': 'Link Garmin, Strava or Intervals.icu (supporting Coros, Suunto, Polar, Apple Watch and more) or import Samsung Health.',
    'how.s3Title': 'Train & shape the app',
    'how.s3Body': 'Use Trainyze in your daily training and send feedback straight to',
    'form.eyebrow': 'JOIN THE BETA',
    'form.title': 'Become one of our first beta testers',
    'form.sub': 'Completely free throughout the beta. Leave your details and we will reach out with an invite.',
    'form.mailLabel': 'Questions or want to email directly?',
    'form.name': 'Name',
    'form.email': 'Email',
    'form.watch': 'Watch / tracker',
    'form.watchOther': 'Other / via Strava',
    'form.goal': 'Next goal',
    'form.goalHalf': 'Half marathon',
    'form.goalMarathon': 'Marathon',
    'form.goalGeneral': 'General running & health',
    'form.note': 'About your training (optional)',
    'form.submit': 'Send beta request',
    'form.privacy': 'Your email is only used to invite you to the Trainyze beta. No spam.',
    'footer.tag': 'Watch-independent running and training app.',
    'footer.app': 'Already a beta tester? Open app →',
  };

  const SV = {};
  document.querySelectorAll('[data-i18n]').forEach(el => {
    SV[el.dataset.i18n] = el.textContent.trim();
  });
  const SV_PH = {};
  document.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
    SV_PH[el.dataset.i18nPlaceholder] = el.getAttribute('placeholder') || '';
  });
  const EN_PH = {
    'form.namePh': 'Your first name',
    'form.emailPh': 'name@example.com',
    'form.notePh': 'E.g. running 4x/week plus strength...',
  };

  let currentLang = 'sv';

  function setLanguage(lang) {
    currentLang = lang === 'en' ? 'en' : 'sv';
    document.documentElement.lang = currentLang;
    const dict = currentLang === 'en' ? EN : SV;
    const phDict = currentLang === 'en' ? EN_PH : SV_PH;
    document.querySelectorAll('[data-i18n]').forEach(el => {
      const val = dict[el.dataset.i18n];
      if (val != null) el.textContent = val;
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach(el => {
      const val = phDict[el.dataset.i18nPlaceholder];
      if (val != null) el.setAttribute('placeholder', val);
    });
    document.querySelectorAll('.lp-lang-btn').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.lang === currentLang);
    });
  }

  document.querySelectorAll('.lp-lang-btn').forEach(btn => {
    btn.addEventListener('click', () => setLanguage(btn.dataset.lang));
  });

  // ── Animated counters & phone charts ──
  function formatCount(val, el) {
    const prefix = el.dataset.prefix || '';
    if (el.dataset.format === 'space') {
      return prefix + Math.round(val).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
    }
    return prefix + Math.round(val);
  }

  function countUp(el) {
    const target = Number(el.dataset.count);
    if (!Number.isFinite(target) || reducedMotion) return;
    const startVal = Math.round(target * 0.35);
    const startTime = performance.now();
    const duration = 680;
    const step = now => {
      const t = Math.min(1, (now - startTime) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      el.textContent = formatCount(startVal + (target - startVal) * eased, el);
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  function animatePane(pane) {
    if (!pane) return;
    pane.classList.remove('is-animated');
    if (reducedMotion) {
      pane.classList.add('is-animated');
      return;
    }
    // Force reflow so SVG/bar transitions replay cleanly on tab switch.
    void pane.offsetWidth;
    requestAnimationFrame(() => pane.classList.add('is-animated'));
    pane.querySelectorAll('[data-count]').forEach(countUp);
  }

  // Interactive phone preview tabs
  document.querySelectorAll('.lp-phone-tab').forEach(tab => {
    tab.addEventListener('click', () => {
      const target = tab.dataset.tab;
      document.querySelectorAll('.lp-phone-tab').forEach(b => {
        const active = b.dataset.tab === target;
        b.classList.toggle('active', active);
        b.setAttribute('aria-selected', String(active));
      });
      document.querySelectorAll('.lp-screen-pane').forEach(pane => {
        const active = pane.dataset.pane === target;
        pane.classList.toggle('active', active);
        if (active) animatePane(pane);
      });
    });
  });

  // ── Scroll reveal choreography ──
  const revealEls = Array.from(document.querySelectorAll('[data-reveal]'));
  if (!reducedMotion && 'IntersectionObserver' in window) {
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (!entry.isIntersecting) return;
        const el = entry.target;
        const delay = Number(el.dataset.delay || 0);
        if (delay) el.style.transitionDelay = `${delay}ms`;
        el.classList.add('is-visible');
        if (el.querySelector('.lp-phone')) {
          setTimeout(() => animatePane(el.querySelector('.lp-screen-pane.active')), delay + 120);
        }
        observer.unobserve(el);
      });
    }, { threshold: 0.12, rootMargin: '0px 0px -32px 0px' });
    revealEls.forEach(el => observer.observe(el));
  } else {
    revealEls.forEach(el => el.classList.add('is-visible'));
    animatePane(document.querySelector('.lp-screen-pane.active'));
  }

  // ── Scroll progress bar & subtle desktop phone parallax ──
  const phoneEl = document.getElementById('lp-phone');
  let scrollTick = false;
  function updateScrollEffects() {
    scrollTick = false;
    const maxScroll = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
    const pct = Math.max(0, Math.min(100, (window.scrollY / maxScroll) * 100));
    document.documentElement.style.setProperty('--scroll-pct', `${pct.toFixed(1)}%`);

    if (phoneEl && !reducedMotion) {
      if (window.innerWidth >= 920) {
        const shift = Math.min(28, window.scrollY * 0.06);
        phoneEl.style.transform = `translate3d(0, ${shift.toFixed(1)}px, 0)`;
      } else {
        phoneEl.style.transform = '';
      }
    }
  }
  window.addEventListener('scroll', () => {
    if (!scrollTick) {
      scrollTick = true;
      requestAnimationFrame(updateScrollEffects);
    }
  }, { passive: true });
  window.addEventListener('resize', updateScrollEffects, { passive: true });
  updateScrollEffects();

  // ── Beta signup form ──
  const form = document.getElementById('lp-beta-form');
  const doneEl = document.getElementById('lp-form-done');
  const submitBtn = document.getElementById('lp-submit');

  if (form) {
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const fd = new FormData(form);
      const payload = {
        name: String(fd.get('name') || '').trim(),
        email: String(fd.get('email') || '').trim(),
        watch: String(fd.get('watch') || '').trim(),
        goal: String(fd.get('goal') || '').trim(),
        note: String(fd.get('note') || '').trim(),
        lang: currentLang,
      };
      if (!payload.name || !payload.email) return;

      submitBtn.disabled = true;
      let savedOnServer = false;
      if (window.location.protocol !== 'file:') {
        try {
          const res = await fetch('/api/beta-signup', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          savedOnServer = res.ok;
        } catch (_) {
          savedOnServer = false;
        }
      }
      submitBtn.disabled = false;

      const subject = encodeURIComponent(`Betaansökan Trainyze (${payload.watch})`);
      const body = encodeURIComponent(
        `Namn: ${payload.name}\nE-post: ${payload.email}\nKlocka: ${payload.watch}\nMål: ${payload.goal}\nKommentar: ${payload.note || '–'}`
      );
      const mailHref = `mailto:beta@trainyze.com?subject=${subject}&body=${body}`;

      doneEl.hidden = false;
      if (savedOnServer) {
        doneEl.textContent = currentLang === 'en'
          ? `Thanks ${payload.name}! Your beta application has been received — we'll email ${payload.email} soon.`
          : `Tack ${payload.name}! Din betaansökan är registrerad — vi hör av oss till ${payload.email} inom kort.`;
        form.reset();
      } else {
        doneEl.innerHTML = '';
        const text = document.createTextNode(
          currentLang === 'en'
            ? 'Preview mode: click below to send your application directly to '
            : 'Förhandsvisning: klicka här för att skicka din ansökan direkt till '
        );
        const link = document.createElement('a');
        link.href = mailHref;
        link.textContent = 'beta@trainyze.com';
        doneEl.append(text, link, '.');
      }
    });
  }
})();
