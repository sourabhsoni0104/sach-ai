// A slow, flowing colour field that leans away from the pointer.
// <canvas data-fluid="#a,#b,#c,#d,#e" data-fluid-dark="..."></canvas>
// Drawn small and stretched, so it costs little. Without WebGL the CSS background shows instead.
{
const FRAG = `precision mediump float;uniform vec2 r;uniform float t;uniform vec3 m;uniform vec3 c[5];
void main(){vec2 u=gl_FragCoord.xy/r,p=u;p.x*=min(r.x/r.y,2.2);vec2 q=m.xy;q.x*=min(r.x/r.y,2.2);
vec2 d=p-q;p+=d*m.z*exp(-7.*dot(d,d));p*=1.25;
for(int i=1;i<5;i++){float n=float(i);p.x+=.55/n*sin(n*1.6*p.y+t+n*1.3);p.y+=.5/n*cos(n*1.4*p.x+t*.8+n*2.1);}
vec3 k=mix(c[0],c[1],smoothstep(-.7,.8,sin(p.x*1.3)));
k=mix(k,c[2],smoothstep(-.1,1.,sin(p.y*1.7+1.)));
k=mix(k,c[3],smoothstep(.1,1.,cos(p.x*1.1+p.y*1.4)));
k=mix(k,c[4],smoothstep(.35,1.,sin(p.y*1.2-p.x*1.6+2.)));
gl_FragColor=vec4(k,1.);}`;
const still = matchMedia('(prefers-reduced-motion: reduce)'), night = matchMedia('(prefers-color-scheme: dark)');
for (const el of document.querySelectorAll('canvas[data-fluid]')) {
  const gl = el.getContext('webgl', { antialias: false, alpha: false, powerPreference: 'low-power' });
  if (!gl) { el.hidden = true; continue; }
  const program = gl.createProgram();
  for (const [type, src] of [[gl.VERTEX_SHADER, 'attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}'], [gl.FRAGMENT_SHADER, FRAG]]) {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); gl.attachShader(program, s);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) { el.hidden = true; continue; }
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0); gl.bindAttribLocation(program, 0, 'a');
  gl.vertexAttribPointer(gl.getAttribLocation(program, 'a'), 2, gl.FLOAT, false, 0, 0);
  const at = n => gl.getUniformLocation(program, n), R = at('r'), T = at('t'), M = at('m'), C = at('c');
  const now = [], goal = [];
  const paint = instant => {
    const list = (night.matches && el.dataset.fluidDark || el.dataset.fluid).split(',');
    goal.splice(0, 15, ...list.flatMap(h => [1, 3, 5].map(i => parseInt(h.trim().slice(i, i + 2), 16) / 255)));
    if (instant || !now.length) now.splice(0, 15, ...goal);
  };
  paint(true);
  const mouse = [.7, .5, 0], aim = [.7, .5, 0];
  let seen = true, last = 0, time = 8 + Math.random() * 20, raf = 0;
  const draw = () => {
    gl.uniform2f(R, el.width, el.height); gl.uniform1f(T, time); gl.uniform3fv(M, mouse); gl.uniform3fv(C, now);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  };
  const frame = ms => {
    raf = 0;
    if (!seen || document.hidden) return;
    const dt = Math.min((ms - last) / 1000, .1);
    if (dt >= .03) {
      last = ms; time += dt * .16; aim[2] *= .985;
      for (let i = 0; i < 3; i++) mouse[i] += (aim[i] - mouse[i]) * .07;
      for (let i = 0; i < 15; i++) now[i] += (goal[i] - now[i]) * .05;
      draw();
    }
    go();
  };
  const go = () => { if (!raf && !still.matches) raf = requestAnimationFrame(frame); };
  const refresh = () => { if (still.matches) { now.splice(0, 15, ...goal); draw(); } else go(); };
  new ResizeObserver(() => {
    el.width = Math.max(2, el.clientWidth * .4 | 0); el.height = Math.max(2, el.clientHeight * .4 | 0);
    gl.viewport(0, 0, el.width, el.height); draw(); go();
  }).observe(el);
  new IntersectionObserver(e => { seen = e[0].isIntersecting; go(); }).observe(el);
  new MutationObserver(() => { paint(); refresh(); }).observe(el, { attributes: true, attributeFilter: ['data-fluid', 'data-fluid-dark'] });
  document.addEventListener('visibilitychange', go);
  still.addEventListener('change', refresh);
  night.addEventListener('change', () => { paint(); refresh(); });
  addEventListener('pointermove', e => {
    const b = el.getBoundingClientRect();
    aim[0] = (e.clientX - b.left) / b.width; aim[1] = 1 - (e.clientY - b.top) / b.height; aim[2] = 1.1;
  }, { passive: true });
}
}
