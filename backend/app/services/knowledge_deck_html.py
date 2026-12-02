"""把知识单元的演示 JSON 渲染成一个自包含的全屏网页。

iOS 端用 WKWebView 直接打开这个页面，公式、表格、流程图、图表和示意图
都与网页端保持一致；页面只依赖同源的 /static/katex 资源，离线也能用。
"""

from __future__ import annotations

import html
import json
from typing import Any

_CSS = """
:root{
  --bg:#f6f1e7; --ink:#1f2328; --body:#3f3a32; --muted:#8a8475;
  --line:#e2dacd; --gold:#b08244; --card:rgba(255,255,255,.72);
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{height:100%;margin:0}
body{
  background:var(--bg);color:var(--ink);
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Noto Sans SC",sans-serif;
  display:flex;flex-direction:column;height:100vh;height:100dvh;overflow:hidden;
}
header{
  display:flex;align-items:center;gap:8px;flex:0 0 auto;
  padding:calc(10px + env(safe-area-inset-top)) 18px 8px;
  font-size:11px;color:var(--muted);
}
header .brand{color:var(--gold);font-weight:600;display:flex;align-items:center;gap:6px}
header .title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
header .toc-btn{
  margin-left:auto;flex:0 0 auto;border:1px solid var(--line);background:rgba(255,255,255,.7);
  color:#5f5a4d;font-size:11px;font-weight:600;border-radius:9px;padding:7px 10px;
}
body.embedded header{padding-right:62px}
main{flex:1 1 auto;min-height:0;display:flex;justify-content:center;overflow:hidden}
#slide{
  width:100%;max-width:960px;overflow-y:auto;-webkit-overflow-scrolling:touch;
  padding:0 22px;
}
.slide-inner{padding:clamp(18px,6vh,56px) 0 24px}
.eyebrow{
  font-size:11px;font-weight:700;letter-spacing:.22em;color:var(--gold);
  text-transform:uppercase;margin-bottom:10px;
}
h1,h2{
  font-family:"Songti SC","Noto Serif SC",Georgia,serif;
  line-height:1.18;margin:0;font-weight:600;
}
h1{font-size:clamp(34px,7vw,64px)}
h2{font-size:clamp(26px,5.4vw,46px)}
.subtitle{font-size:clamp(16px,2.4vw,22px);line-height:1.7;color:#5f5a4d;margin:18px 0 0}
.blocks{display:flex;flex-direction:column;gap:16px;margin-top:22px}
.text-block{font-size:clamp(15px,2vw,19px);line-height:1.8;color:var(--body);white-space:pre-wrap}
ul.bullets,ol.steps{margin:0;padding:0;list-style:none}
ul.bullets li{display:flex;gap:10px;font-size:clamp(15px,2vw,19px);line-height:1.75;color:var(--body);margin:8px 0}
ul.bullets li::before{content:"";flex:0 0 auto;width:6px;height:6px;border-radius:50%;background:var(--gold);margin-top:.62em}
ol.steps li{display:flex;gap:10px;font-size:clamp(15px,2vw,19px);line-height:1.75;color:var(--body);margin:8px 0}
ol.steps li .num{
  flex:0 0 auto;width:26px;height:26px;border-radius:50%;background:#efe4d3;color:#8a6a24;
  font-size:12px;font-weight:700;display:flex;align-items:center;justify-content:center;margin-top:2px;
}
.formula-card,.card{
  border:1px solid var(--line);background:var(--card);border-radius:16px;
  padding:16px 18px;overflow-x:auto;
}
.formula{font-size:clamp(16px,2.4vw,22px);text-align:center;color:var(--ink)}
.formula .katex-display{margin:.35em 0}
.caption{font-size:11px;color:var(--muted);margin-top:8px;line-height:1.5}
.formula-card .caption{text-align:center}
.table-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:14px;background:var(--card)}
table{width:100%;border-collapse:collapse;text-align:left;font-size:14px}
th{background:#f1ece2;color:#5f5a4d;font-weight:600;white-space:nowrap}
th,td{border-bottom:1px solid #efe8dc;padding:9px 12px;line-height:1.55;vertical-align:top}
tr:last-child td{border-bottom:0}
.callout{border:1px solid var(--line);border-radius:14px;padding:13px 16px}
.callout .callout-title{font-size:11px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;margin-bottom:4px}
.callout.key{background:#fdf6e5;border-color:#e6d3ae}
.callout.key .callout-title{color:#8a6a24}
.callout.tip{background:#eef7f2;border-color:#c8ded4}
.callout.tip .callout-title{color:#2f5d50}
.callout.warn{background:#fbe9e7;border-color:#ecc9c2}
.callout.warn .callout-title{color:#a33a2a}
.callout p{margin:0;font-size:15px;line-height:1.7;color:var(--body)}
.compare{display:grid;grid-template-columns:1fr;gap:10px}
.compare-card{border:1px solid var(--line);border-radius:14px;padding:13px 16px}
.compare-card.left{background:#fdf6e5;border-color:#e6d3ae}
.compare-card.right{background:#eef4fa;border-color:#c9d9e8}
.compare-card .compare-title{font-size:11px;font-weight:700;letter-spacing:.12em;margin-bottom:6px}
.compare-card.left .compare-title{color:#8a6a24}
.compare-card.right .compare-title{color:#3f5f7a}
.compare-card ul{margin:0;padding-left:18px}
.compare-card li{font-size:14px;line-height:1.7;color:var(--body);margin:4px 0}
.example{display:flex;flex-direction:column;gap:10px}
.example .badge{display:inline-block;border-radius:6px;padding:2px 8px;font-size:10px;font-weight:700;margin-bottom:6px}
.example .question{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:13px 16px}
.example .question .badge{background:#f0ebe1;color:#6b6459}
.example .answer{background:#f2f8f4;border:1px solid #d6e4dc;border-radius:14px;padding:13px 16px}
.example .answer .badge{background:#e1efe8;color:#2f5d50}
.example p{margin:0;font-size:15px;line-height:1.7;color:var(--body);white-space:pre-wrap}
.flow{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.flow.vertical{flex-direction:column;align-items:stretch}
.flow .node{
  border:1px solid #d8c39a;background:rgba(255,255,255,.82);border-radius:12px;
  padding:9px 13px;font-size:14px;line-height:1.5;text-align:center;color:var(--body);
}
.flow.vertical .node{width:100%}
.flow .arrow{color:var(--gold);font-size:15px;flex:0 0 auto;text-align:center}
.chart-wrap{border:1px solid var(--line);border-radius:16px;background:var(--card);padding:12px;overflow-x:auto}
.chart-wrap svg{display:block;width:100%;height:auto;max-height:36vh;margin:0 auto}
.svg-wrap{border:1px solid var(--line);border-radius:16px;background:var(--card);padding:12px;text-align:center}
.svg-wrap img{max-width:100%;max-height:50vh;height:auto}
blockquote{
  margin:0;border-left:4px solid var(--gold);background:rgba(255,255,255,.62);
  border-radius:0 12px 12px 0;padding:12px 16px;
}
blockquote .source{font-size:10px;color:#a59d90;margin-bottom:3px}
blockquote p{margin:0;font-family:"Songti SC","Noto Serif SC",serif;font-size:15px;line-height:1.75;color:#4a463f}
footer{flex:0 0 auto;padding:8px 18px calc(12px + env(safe-area-inset-bottom))}
.progress{height:4px;background:#e2dacd;border-radius:999px;overflow:hidden}
.progress span{display:block;height:100%;background:var(--gold);border-radius:999px;transition:width .2s}
.controls{display:flex;align-items:center;justify-content:center;gap:20px;margin-top:9px;font-size:11px;color:var(--muted)}
.controls button{
  border:1px solid var(--line);background:rgba(255,255,255,.75);color:#6b6459;
  border-radius:9px;padding:7px 13px;font-size:12px;font-weight:600;
}
.controls button:disabled{opacity:.3}
.toc{position:fixed;inset:0;z-index:20;display:none}
.toc.open{display:flex}
.toc .mask{position:absolute;inset:0;background:rgba(0,0,0,.25);border:0}
.toc .panel{
  position:relative;z-index:1;width:min(82vw,340px);height:100%;background:#fbf8f1;
  border-right:1px solid var(--line);box-shadow:0 20px 60px rgba(0,0,0,.18);
  display:flex;flex-direction:column;
  padding-top:calc(10px + env(safe-area-inset-top));
}
.toc .panel-head{display:flex;align-items:center;justify-content:space-between;padding:8px 16px 10px;border-bottom:1px solid var(--line)}
.toc .panel-head b{font-size:13px}
.toc .panel-head button{border:0;background:transparent;font-size:18px;color:var(--muted);padding:4px 8px}
.toc .items{overflow-y:auto;padding:8px}
.toc .items button{
  display:block;width:100%;text-align:left;border:0;background:transparent;
  border-radius:10px;padding:10px 12px;margin-bottom:2px;
}
.toc .items button.active{background:#f1ece2}
.toc .items .kicker{font-size:10px;color:#a59d90;margin-bottom:2px}
.toc .items .label{font-size:12px;font-weight:600;color:var(--ink);line-height:1.45}
@media (min-width:720px){
  .compare{grid-template-columns:1fr 1fr}
  #slide{padding:0 28px}
}
"""

_JS = """
(function () {
  if (window.webkit && window.webkit.messageHandlers) {
    document.body.classList.add('embedded');
  }
  var deck = {};
  try { deck = JSON.parse(document.getElementById('deck').textContent || '{}'); } catch (e) {}
  var slides = Array.isArray(deck.slides) ? deck.slides : [];
  var index = 0;
  var root = document.getElementById('slide');
  var toc = document.getElementById('toc');
  var tocItems = document.getElementById('toc-items');
  var counter = document.getElementById('counter');
  var progress = document.getElementById('progress');
  var slideLabel = document.getElementById('slide-label');
  var prevBtn = document.getElementById('prev');
  var nextBtn = document.getElementById('next');
  var startX = null;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function add(container, child) {
    if (child) container.appendChild(child);
    return container;
  }
  function caption(text) {
    return text ? el('div', 'caption', text) : null;
  }

  function renderBullets(items) {
    var list = el('ul', 'bullets');
    (items || []).forEach(function (item) { add(list, el('li', '', item)); });
    return list;
  }
  function renderSteps(items) {
    var list = el('ol', 'steps');
    (items || []).forEach(function (item, position) {
      var li = el('li');
      add(li, el('span', 'num', String(position + 1)));
      add(li, el('span', '', item));
      add(list, li);
    });
    return list;
  }
  function renderTable(block) {
    var wrap = el('div', 'table-wrap');
    var table = el('table');
    var thead = el('thead');
    var headRow = el('tr');
    (block.headers || []).forEach(function (header) {
      add(headRow, el('th', '', header));
    });
    add(thead, headRow);
    add(table, thead);
    var tbody = el('tbody');
    (block.rows || []).forEach(function (row) {
      var tr = el('tr');
      (row || []).forEach(function (cell) { add(tr, el('td', '', cell)); });
      add(tbody, tr);
    });
    add(table, tbody);
    add(wrap, table);
    var holder = el('div');
    add(holder, wrap);
    add(holder, caption(block.caption));
    return holder;
  }
  function renderCallout(block) {
    var box = el('div', 'callout ' + (block.tone || 'key'));
    if (block.title) add(box, el('div', 'callout-title', block.title));
    add(box, el('p', '', block.text || ''));
    return box;
  }
  function renderCompare(block) {
    var grid = el('div', 'compare');
    [['left', block.left], ['right', block.right]].forEach(function (pair) {
      var side = pair[1] || {};
      var card = el('div', 'compare-card ' + pair[0]);
      if (side.title) add(card, el('div', 'compare-title', side.title));
      var list = el('ul');
      (side.items || []).forEach(function (item) { add(list, el('li', '', item)); });
      add(card, list);
      add(grid, card);
    });
    return grid;
  }
  function renderExample(block) {
    var wrap = el('div', 'example');
    var question = el('div', 'question');
    add(question, el('span', 'badge', '题目'));
    add(question, el('p', '', block.question || ''));
    add(wrap, question);
    if (block.solution) {
      var answer = el('div', 'answer');
      add(answer, el('span', 'badge', '解析'));
      add(answer, el('p', '', block.solution));
      add(wrap, answer);
    }
    return wrap;
  }
  function renderFlow(block) {
    var wrap = el('div');
    var vertical = block.direction === 'vertical';
    var flow = el('div', 'flow' + (vertical ? ' vertical' : ''));
    (block.nodes || []).forEach(function (node, position) {
      if (position > 0) add(flow, el('span', 'arrow', vertical ? '↓' : '→'));
      add(flow, el('div', 'node', node));
    });
    add(wrap, flow);
    add(wrap, caption(block.caption));
    return wrap;
  }
  function svgEl(tag, attrs) {
    var node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    Object.keys(attrs || {}).forEach(function (key) {
      node.setAttribute(key, attrs[key]);
    });
    return node;
  }
  function renderChart(block) {
    var labels = block.labels || [];
    var series = (block.series || []).filter(function (item) {
      return item && Array.isArray(item.values) && item.values.length;
    });
    if (!labels.length || !series.length) return null;
    var width = 640, height = 320, padLeft = 46, padRight = 18,
        padTop = 28, padBottom = 52;
    var plotWidth = width - padLeft - padRight;
    var plotHeight = height - padTop - padBottom;
    var allValues = [];
    series.forEach(function (item) {
      item.values.forEach(function (value) {
        var number = Number(value);
        if (isFinite(number)) allValues.push(number);
      });
    });
    var maxValue = Math.max.apply(null, [1].concat(allValues));
    var minValue = Math.min.apply(null, [0].concat(allValues));
    var range = maxValue - minValue || 1;
    var stepX = plotWidth / Math.max(labels.length, 1);
    var colors = ['#b08244', '#2f5d50', '#3f5f7a'];
    function yOf(value) {
      return padTop + plotHeight - ((value - minValue) / range) * plotHeight;
    }
    var svg = svgEl('svg', {
      viewBox: '0 0 ' + width + ' ' + height,
      role: 'img',
      'aria-label': block.caption || '数据图表'
    });
    for (var grid = 0; grid <= 4; grid += 1) {
      var gridY = padTop + plotHeight - (grid / 4) * plotHeight;
      var gridValue = minValue + (range * grid) / 4;
      svg.appendChild(svgEl('line', {
        x1: padLeft, y1: gridY, x2: width - padRight, y2: gridY,
        stroke: '#e2dacd', 'stroke-width': 1,
        'stroke-dasharray': grid === 0 ? '' : '3 4'
      }));
      var valueText = svgEl('text', {
        x: padLeft - 8, y: gridY + 4, 'text-anchor': 'end',
        'font-size': 11, fill: '#8a8475'
      });
      valueText.textContent = String(Math.round(gridValue));
      svg.appendChild(valueText);
    }
    if (block.kind === 'line') {
      series.forEach(function (item, seriesIndex) {
        var points = labels.map(function (_, labelIndex) {
          var value = Number(item.values[labelIndex] || 0);
          return (padLeft + stepX * labelIndex + stepX / 2) + ',' + yOf(value);
        }).join(' ');
        svg.appendChild(svgEl('polyline', {
          points: points, fill: 'none',
          stroke: colors[seriesIndex % colors.length], 'stroke-width': 2.5,
          'stroke-linecap': 'round', 'stroke-linejoin': 'round'
        }));
        labels.forEach(function (_, labelIndex) {
          var value = Number(item.values[labelIndex] || 0);
          svg.appendChild(svgEl('circle', {
            cx: padLeft + stepX * labelIndex + stepX / 2,
            cy: yOf(value), r: 3.5,
            fill: colors[seriesIndex % colors.length]
          }));
        });
      });
    } else {
      labels.forEach(function (_, labelIndex) {
        var groupWidth = stepX * 0.62;
        var barWidth = groupWidth / series.length;
        series.forEach(function (item, seriesIndex) {
          var value = Number(item.values[labelIndex] || 0);
          var x = padLeft + stepX * labelIndex + stepX / 2
            - groupWidth / 2 + seriesIndex * barWidth;
          var y = yOf(value);
          svg.appendChild(svgEl('rect', {
            x: x + 1, y: y,
            width: Math.max(2, barWidth - 3),
            height: Math.max(0, padTop + plotHeight - y),
            rx: 3, fill: colors[seriesIndex % colors.length], opacity: 0.85
          }));
        });
      });
    }
    labels.forEach(function (label, labelIndex) {
      var text = svgEl('text', {
        x: padLeft + stepX * labelIndex + stepX / 2,
        y: height - padBottom + 20, 'text-anchor': 'middle',
        'font-size': 11, fill: '#6b6459'
      });
      text.textContent = label.length > 6 ? label.slice(0, 6) + '…' : label;
      svg.appendChild(text);
    });
    if (series.length > 1) {
      series.forEach(function (item, seriesIndex) {
        svg.appendChild(svgEl('rect', {
          x: padLeft + seriesIndex * 110, y: 8, width: 10, height: 10,
          rx: 2, fill: colors[seriesIndex % colors.length]
        }));
        var legend = svgEl('text', {
          x: padLeft + seriesIndex * 110 + 15, y: 17,
          'font-size': 11, fill: '#6b6459'
        });
        legend.textContent = item.name || ('系列 ' + (seriesIndex + 1));
        svg.appendChild(legend);
      });
    }
    var wrap = el('div', 'chart-wrap');
    add(wrap, svg);
    var holder = el('div');
    add(holder, wrap);
    add(holder, caption(block.caption));
    return holder;
  }
  function renderSvg(block) {
    var code = (block.code || '').trim();
    if (code.indexOf('<svg') !== 0) return null;
    var wrap = el('div', 'svg-wrap');
    var image = document.createElement('img');
    image.alt = block.caption || '示意图';
    image.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(code);
    add(wrap, image);
    var holder = el('div');
    add(holder, wrap);
    add(holder, caption(block.caption));
    return holder;
  }
  function renderBlock(block) {
    if (!block || !block.type) return null;
    if (block.type === 'text') return el('div', 'text-block', block.text || '');
    if (block.type === 'bullets') return renderBullets(block.items);
    if (block.type === 'steps') return renderSteps(block.items);
    if (block.type === 'formula') {
      var card = el('div', 'formula-card');
      add(card, el('div', 'formula', '$$' + (block.latex || '') + '$$'));
      add(card, caption(block.caption));
      return card;
    }
    if (block.type === 'table') return renderTable(block);
    if (block.type === 'callout') return renderCallout(block);
    if (block.type === 'compare') return renderCompare(block);
    if (block.type === 'example') return renderExample(block);
    if (block.type === 'flow') return renderFlow(block);
    if (block.type === 'chart') return renderChart(block);
    if (block.type === 'svg') return renderSvg(block);
    if (block.type === 'quote') {
      var quote = el('blockquote');
      if (block.source) add(quote, el('div', 'source', block.source));
      add(quote, el('p', '', block.text || ''));
      return quote;
    }
    return null;
  }
  function renderSlide(slide) {
    slide = slide || {};
    var inner = el('div', 'slide-inner');
    var isCover = slide.layout === 'cover';
    add(inner, el('div', 'eyebrow', slide.eyebrow || (isCover ? '知识单元' : '知识讲解')));
    if (slide.title) {
      add(inner, el(isCover ? 'h1' : 'h2', '', slide.title));
    }
    if (slide.subtitle) add(inner, el('p', 'subtitle', slide.subtitle));
    var blocks = slide.blocks || [];
    if (blocks.length) {
      var box = el('div', 'blocks');
      blocks.forEach(function (block) {
        var node = renderBlock(block);
        if (node) add(box, node);
      });
      add(inner, box);
    }
    return inner;
  }
  function clamp(value) {
    return Math.max(0, Math.min(slides.length - 1, value));
  }
  function updateChrome() {
    counter.textContent = (index + 1) + ' / ' + slides.length;
    progress.style.width = ((index + 1) / slides.length * 100) + '%';
    slideLabel.textContent = (slides[index] && slides[index].title) || '';
    prevBtn.disabled = index === 0;
    nextBtn.disabled = index === slides.length - 1;
    Array.prototype.forEach.call(tocItems.querySelectorAll('button'), function (button, position) {
      button.classList.toggle('active', position === index);
    });
  }
  function fitFormulas() {
    Array.prototype.forEach.call(root.querySelectorAll('.formula'), function (box) {
      var display = box.querySelector('.katex-display');
      if (!display) return;
      display.style.zoom = '';
      var available = box.clientWidth - 8;
      var width = display.scrollWidth;
      if (available > 0 && width > available) {
        display.style.zoom = String(Math.max(0.55, available / width));
      }
    });
  }
  function show(nextIndex) {
    if (!slides.length) return;
    index = clamp(nextIndex);
    root.replaceChildren(renderSlide(slides[index]));
    root.scrollTop = 0;
    if (window.renderMathInElement) {
      try {
        window.renderMathInElement(root, {
          delimiters: [
            { left: '$$', right: '$$', display: true },
            { left: '$', right: '$', display: false }
          ],
          throwOnError: false
        });
      } catch (e) {}
    }
    fitFormulas();
    setTimeout(fitFormulas, 350);
    updateChrome();
  }
  function next() { if (index < slides.length - 1) show(index + 1); }
  function prev() { if (index > 0) show(index - 1); }

  slides.forEach(function (slide, position) {
    var button = el('button');
    add(button, el('div', 'kicker', (position + 1) + '. ' + ((slide && slide.eyebrow) || '幻灯片')));
    add(button, el('div', 'label', (slide && slide.title) || ('第 ' + (position + 1) + ' 页')));
    button.addEventListener('click', function () { closeToc(); show(position); });
    tocItems.appendChild(button);
  });
  function openToc() { toc.classList.add('open'); }
  function closeToc() { toc.classList.remove('open'); }

  document.getElementById('toc-btn').addEventListener('click', openToc);
  document.getElementById('toc-close').addEventListener('click', closeToc);
  document.getElementById('toc-mask').addEventListener('click', closeToc);
  prevBtn.addEventListener('click', prev);
  nextBtn.addEventListener('click', next);

  document.addEventListener('keydown', function (event) {
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown' || event.key === ' ' || event.key === 'PageDown') {
      event.preventDefault(); next();
    } else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp' || event.key === 'PageUp') {
      event.preventDefault(); prev();
    } else if (event.key === 'Home') {
      event.preventDefault(); show(0);
    } else if (event.key === 'End') {
      event.preventDefault(); show(slides.length - 1);
    } else if (event.key === 'Escape') {
      closeToc();
    }
  });

  root.addEventListener('touchstart', function (event) {
    var target = event.target;
    if (target && target.closest &&
        target.closest('.formula-card,.table-wrap,.chart-wrap,.svg-wrap')) {
      startX = null;
      return;
    }
    startX = event.touches[0] ? event.touches[0].clientX : null;
  }, { passive: true });
  root.addEventListener('touchend', function (event) {
    if (startX == null) return;
    var endX = event.changedTouches[0] ? event.changedTouches[0].clientX : startX;
    var delta = endX - startX;
    startX = null;
    if (Math.abs(delta) < 50) return;
    if (delta < 0) next(); else prev();
  });

  window.addEventListener('resize', function () {
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(fitFormulas);
    else fitFormulas();
  });
  window.addEventListener('load', fitFormulas);

  if (slides.length) show(0);
})();
"""


def _esc(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def _deck_json(deck: dict[str, Any]) -> str:
    raw = json.dumps(deck, ensure_ascii=False)
    # 防止演示内容里的 </script> 提前结束脚本块
    return raw.replace("</", "<\\/")


def render_presentation_html(title: str, deck: dict[str, Any]) -> str:
    safe_title = _esc(title)
    return (
        "<!doctype html><html lang='zh-CN'><head>"
        "<meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1, "
        "viewport-fit=cover, maximum-scale=1'>"
        "<meta name='theme-color' content='#f6f1e7'>"
        "<link rel='icon' href='data:,'>"
        f"<title>知识演示 · {safe_title}</title>"
        "<link rel='stylesheet' href='/static/katex/katex.min.css'>"
        f"<style>{_CSS}</style>"
        "</head><body>"
        "<header>"
        "<span class='brand'>◈ 知识演示</span>"
        f"<span class='title'>· {safe_title}</span>"
        "<button class='toc-btn' id='toc-btn' type='button'>目录</button>"
        "</header>"
        "<main><div id='slide'></div></main>"
        "<footer>"
        "<div class='progress'><span id='progress' style='width:0'></span></div>"
        "<div class='controls'>"
        "<button id='prev' type='button'>上一页</button>"
        "<span id='counter'>1 / 1</span>"
        "<button id='next' type='button'>下一页</button>"
        "</div>"
        "<div class='caption' id='slide-label' style='text-align:center;margin-top:6px'></div>"
        "</footer>"
        "<div class='toc' id='toc'>"
        "<button class='mask' id='toc-mask' type='button' aria-label='关闭目录'></button>"
        "<aside class='panel'>"
        "<div class='panel-head'><b>目录</b>"
        "<button id='toc-close' type='button' aria-label='关闭目录'>×</button></div>"
        "<div class='items' id='toc-items'></div>"
        "</aside></div>"
        "<script id='deck' type='application/json'>"
        + _deck_json(deck)
        + "</script>"
        "<script src='/static/katex/katex.min.js'></script>"
        "<script src='/static/katex/contrib/auto-render.min.js'></script>"
        f"<script>{_JS}</script>"
        "</body></html>"
    )


def render_empty_presentation_html(title: str) -> str:
    safe_title = _esc(title)
    return (
        "<!doctype html><html lang='zh-CN'><head>"
        "<meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1, "
        "viewport-fit=cover'>"
        "<link rel='icon' href='data:,'>"
        f"<title>知识演示 · {safe_title}</title>"
        f"<style>{_CSS}</style>"
        "</head><body>"
        "<header><span class='brand'>◈ 知识演示</span>"
        f"<span class='title'>· {safe_title}</span></header>"
        "<main><div id='slide'><div class='slide-inner'>"
        "<div class='eyebrow'>还没有演示</div>"
        "<h2>这套知识单元还没有生成演示</h2>"
        "<p class='subtitle'>回到知识挖掘，点这条知识旁边的「生成演示」，生成后再打开。</p>"
        "</div></div></main>"
        "</body></html>"
    )
