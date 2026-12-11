/* Trainyze — public landing interactions & scroll animations.
   Progressive enhancement: everything stays readable without JS, and
   prefers-reduced-motion skips animations cleanly. */
(function () {
  'use strict';

  var reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var nav = document.getElementById('lp-nav');
  var heroMock = document.getElementById('lp-hero-mock');

  /* ── Sticky nav + scroll progress bar + subtle scroll parallax ── */
  var scrollTick = false;
  function syncScroll() {
    scrollTick = false;
    var y = window.scrollY || 0;
    if (nav) {
      nav.classList.toggle('is-scrolled', y > 12);
    }
    var maxScroll = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
    var pct = Math.max(0, Math.min(100, (y / maxScroll) * 100));
    document.documentElement.style.setProperty('--lp-scroll', pct.toFixed(1) + '%');

    if (heroMock && !reduceMotion && window.innerWidth >= 1080) {
      var shift = Math.min(22, y * 0.045);
      heroMock.style.transform = 'translate3d(0, ' + shift.toFixed(1) + 'px, 0)';
    } else if (heroMock) {
      heroMock.style.transform = '';
    }
  }
  syncScroll();
  window.addEventListener('scroll', function () {
    if (!scrollTick) {
      scrollTick = true;
      requestAnimationFrame(syncScroll);
    }
  }, { passive: true });
  window.addEventListener('resize', syncScroll, { passive: true });

  /* ── Number counter: 0 -> target when revealed ── */
  function formatNumber(n, useComma) {
    var rounded = Math.round(n);
    return useComma ? rounded.toLocaleString('en-US') : String(rounded);
  }

  function runCounter(el) {
    var target = parseFloat(el.getAttribute('data-count'));
    if (isNaN(target)) return;
    var useComma = el.getAttribute('data-comma') === '1';
    if (reduceMotion) {
      el.textContent = formatNumber(target, useComma);
      return;
    }

    var duration = 1350;
    var start = null;

    function frame(now) {
      if (start === null) start = now;
      var p = Math.min((now - start) / duration, 1);
      var eased = p === 1 ? 1 : 1 - Math.pow(2, -10 * p);
      el.textContent = formatNumber(target * eased, useComma);
      if (p < 1) requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }

  /* ── Readiness SVG ring draw-in ── */
  function runRing(ring) {
    var pct = parseFloat(ring.getAttribute('data-ring'));
    var circle = ring.querySelector('.lp-ring-value');
    if (!circle || isNaN(pct)) return;

    var r = circle.r && circle.r.baseVal ? circle.r.baseVal.value : 41;
    var circumference = 2 * Math.PI * r;
    circle.style.strokeDasharray = String(circumference);
    circle.style.strokeDashoffset = String(circumference * (1 - pct / 100));
  }

  /* ── Scroll reveal observer ── */
  var revealables = Array.prototype.slice.call(document.querySelectorAll('.lp-reveal'));

  function activate(el) {
    el.classList.add('is-visible');
    Array.prototype.forEach.call(el.querySelectorAll('[data-count]'), runCounter);
    Array.prototype.forEach.call(el.querySelectorAll('[data-ring]'), runRing);
  }

  if (!('IntersectionObserver' in window) || reduceMotion) {
    revealables.forEach(activate);
  } else {
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        activate(entry.target);
        observer.unobserve(entry.target);
      });
    }, { threshold: 0.14, rootMargin: '0px 0px -48px 0px' });

    revealables.forEach(function (el, i) {
      el.style.transitionDelay = Math.min(i % 3, 2) * 75 + 'ms';
      observer.observe(el);
    });
  }

  /* ── Interactive iPhone bottom tabs ── */
  var phoneTabs = Array.prototype.slice.call(document.querySelectorAll('[data-phone-tab]'));
  var phonePanes = Array.prototype.slice.call(document.querySelectorAll('[data-phone-pane]'));

  phoneTabs.forEach(function (tab) {
    tab.addEventListener('click', function () {
      var target = tab.getAttribute('data-phone-tab');
      phoneTabs.forEach(function (btn) {
        var active = btn.getAttribute('data-phone-tab') === target;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-selected', String(active));
      });
      phonePanes.forEach(function (pane) {
        var active = pane.getAttribute('data-phone-pane') === target;
        pane.classList.toggle('is-active', active);
        if (active) {
          Array.prototype.forEach.call(pane.querySelectorAll('[data-count]'), runCounter);
          Array.prototype.forEach.call(pane.querySelectorAll('[data-ring]'), runRing);
        }
      });
    });
  });

  /* ── Open Beta signup form ── */
  var form = document.getElementById('lp-beta-form');
  var doneEl = document.getElementById('lp-beta-done');
  var submitBtn = document.getElementById('lp-beta-submit');

  if (form && doneEl && submitBtn) {
    form.addEventListener('submit', async function (event) {
      event.preventDefault();
      var fd = new FormData(form);
      var payload = {
        name: String(fd.get('name') || '').trim(),
        email: String(fd.get('email') || '').trim(),
        watch: String(fd.get('watch') || '').trim(),
        goal: String(fd.get('goal') || '').trim(),
        note: String(fd.get('note') || '').trim(),
        lang: 'en',
      };
      if (!payload.name || !payload.email) return;

      submitBtn.disabled = true;
      var saved = false;
      if (window.location.protocol !== 'file:') {
        try {
          var res = await fetch('/api/beta-signup', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          saved = res.ok;
        } catch (_) {
          saved = false;
        }
      }
      submitBtn.disabled = false;

      doneEl.hidden = false;
      if (saved) {
        doneEl.textContent = 'Thanks ' + payload.name + '! Your beta application has been received — we will reach out to ' + payload.email + ' soon.';
        form.reset();
      } else {
        doneEl.textContent = '';
        var subject = encodeURIComponent('Trainyze Beta Application (' + payload.watch + ')');
        var body = encodeURIComponent(
          'Name: ' + payload.name + '\nEmail: ' + payload.email + '\nWatch: ' + payload.watch + '\nGoal: ' + payload.goal + '\nNote: ' + (payload.note || '-')
        );
        doneEl.appendChild(document.createTextNode('Click here to send your application directly to '));
        var link = document.createElement('a');
        link.href = 'mailto:beta@trainyze.com?subject=' + subject + '&body=' + body;
        link.textContent = 'beta@trainyze.com';
        doneEl.appendChild(link);
        doneEl.appendChild(document.createTextNode('.'));
      }
    });
  }
})();
