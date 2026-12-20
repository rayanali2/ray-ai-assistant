import { SEGMENT_STRIDE, buildBrain, buildFloor, buildShell } from "@/lib/core/geometry";
import { LOOKS, approach, blendLook, type CoreLook, type CoreState } from "@/lib/core/states";

/**
 * Draws the core with plain WebGL2.
 *
 * Three passes: the folded surface (which writes depth, so the far side is genuinely
 * behind the near side), the luminous paths and dots added on top, then a small bloom
 * chain. There is no scene graph because there is only ever one object.
 */

const COMMON = `#version 300 es
precision highp float;
uniform mat4 uProjection; uniform mat4 uView;
uniform float uTime, uLevel, uPulse, uSeedTime;
`;

// Sound moves the surface as two slow standing waves, so it swells instead of jittering.
const SWELL = `
vec3 swell(vec3 p){
  float l=length(p); vec3 n=p/max(l,1e-4);
  float w=sin(n.y*5.0+uTime*2.6)*.5+sin(n.x*4.0-n.z*5.0-uTime*3.4)*.5;
  return p*(1.0+uPulse+uLevel*(.035+.055*w));
}`;

const SURFACE_VS = `${COMMON}${SWELL}
layout(location=0) in vec3 aPosition; layout(location=1) in vec3 aNormal; layout(location=2) in float aRidge;
out vec3 vNormal, vEye; out float vRidge; out vec3 vLocal;
void main(){ vec4 p=uView*vec4(swell(aPosition),1.); vEye=p.xyz; vNormal=mat3(uView)*aNormal; vRidge=aRidge; vLocal=aPosition; gl_Position=uProjection*p; }`;
const SURFACE_FS = `#version 300 es
precision highp float; in vec3 vNormal, vEye, vLocal; in float vRidge; out vec4 o;
uniform vec3 uPath, uSignal; uniform float uEnergy, uLevel, uTime;
void main(){
  vec3 n=normalize(vNormal), v=normalize(-vEye);
  float rim=pow(1.-max(dot(n,v),0.),2.6);
  float key=max(dot(n,normalize(vec3(-.45,.8,.5))),0.);
  float fill=max(dot(n,normalize(vec3(.8,-.35,.3))),0.);
  float crown=smoothstep(.15,1.,vRidge);
  vec3 c=uPath*(.002+.34*key*key*key*crown*crown+.05*fill*crown);
  vec3 h=normalize(normalize(vec3(-.45,.8,.5))+v);
  c+=uSignal*pow(max(dot(n,h),0.),26.)*.2*crown;
  c+=mix(uPath,uSignal,.3)*rim*(.34+.3*uLevel)*crown;
  // Light wells up out of the folds, so the form glows from inside.
  c+=uPath*pow(1.-crown,3.)*.12*(.7+uLevel*1.2);
  o=vec4(c*uEnergy,1.);
}`;

const PATH_VS = `${COMMON}${SWELL}
layout(location=0) in vec2 aCorner;
layout(location=1) in vec3 aFrom; layout(location=2) in vec3 aTo; layout(location=3) in vec4 aMeta;
uniform vec2 uViewport; uniform float uWidth;
out float vAcross, vLength, vSeed, vWeight, vFacing;
void main(){
  vec4 a=uView*vec4(swell(aFrom),1.), b=uView*vec4(swell(aTo),1.);
  vec4 ca=uProjection*a, cb=uProjection*b;
  vec2 sa=ca.xy/ca.w*uViewport, sb=cb.xy/cb.w*uViewport;
  vec2 dir=normalize(sb-sa+vec2(1e-5)); vec2 side=vec2(-dir.y,dir.x);
  vec4 c=mix(ca,cb,aCorner.x);
  float w=uWidth*mix(.55,1.,aMeta.w);
  vec2 offset=side*aCorner.y*w;
  c.xy+=offset/uViewport*c.w; c.z-=.0015*c.w;
  gl_Position=c; vAcross=aCorner.y; vLength=mix(aMeta.x,aMeta.y,aCorner.x); vSeed=aMeta.z; vWeight=aMeta.w;
  vec3 n=normalize(mat3(uView)*aFrom); vFacing=smoothstep(-.15,.75,n.z);
}`;
const PATH_FS = `#version 300 es
precision highp float; in float vAcross,vLength,vSeed,vWeight,vFacing; out vec4 o;
uniform vec3 uPath,uSignal; uniform float uEnergy,uFlow,uDensity,uDim,uLevel;
void main(){
  float edge=exp(-vAcross*vAcross*3.2);
  // Signals: a bright head with a tail, spaced along the path, each path on its own clock.
  float gap=mix(2.6,.95,clamp(uDensity*.5,0.,1.));
  float t=fract(vLength/gap-uFlow*(.6+.8*vSeed)+vSeed*7.);
  float head=pow(t,9.)*smoothstep(1.,.985,t);
  float alive=step(fract(vSeed*91.7),.35+uDensity*.4);
  float breath=.72+.28*sin(uFlow*2.+vSeed*40.);
  vec3 c=uPath*(.85+.9*uLevel)*breath*vWeight+uSignal*head*alive*(1.5*vWeight+.2);
  o=vec4(c*edge*uEnergy*uDim*mix(.25,1.,vFacing),1.);
}`;

const DOT_VS = `${COMMON}
layout(location=0) in vec4 aDot;
uniform float uShell,uPixel,uMode; uniform mat4 uFloorView;
out float vAlpha;
void main(){
  if(uMode<.5){
    vec3 n=aDot.xyz; float seed=aDot.w;
    float w=sin(n.y*9.+uTime*1.7+seed)*.5+.5;
    float r=uShell*(1.+uLevel*.16*w+.012*sin(uTime*.9+seed*20.));
    float a=uTime*.05*(n.y>0.?1.:-.7); float s=sin(a),c=cos(a);
    vec4 p=uView*vec4(vec3(n.x*c-n.z*s,n.y,n.x*s+n.z*c)*r,1.);
    vec3 e=normalize(mat3(uView)*n);
    // Only the limb is visible: the shell frames the brain and never veils it.
    float limb=pow(1.-abs(e.z),2.4);
    float sweep=pow(.5+.5*sin(atan(e.y,e.x)+uTime*.35),5.);
    vAlpha=limb*(.45+1.5*sweep+uLevel*.9)*(.35+.65*fract(seed*13.));
    gl_Position=uProjection*p; gl_PointSize=uPixel*(1.5+2.2*fract(seed*7.))*(5./-p.z);
  } else {
    float x=aDot.x*6.5, z=-aDot.y*7.+2.2;
    float h=sin(x*1.1+uTime*.45)*.12+sin(x*.6-z*1.3+uTime*.6)*.14+sin(z*2.1+uTime*.3)*.05;
    vec4 p=uFloorView*vec4(x,h*(1.+uLevel*1.8),z,1.);
    gl_Position=uProjection*p; gl_PointSize=uPixel*2.2*(5./-p.z);
    // The brain lights the ground: crests catch it, brightest straight below.
    float pool=exp(-aDot.x*aDot.x*5.5)*(.45+.55*smoothstep(1.,.35,aDot.y));
    vAlpha=(.16+.84*smoothstep(-.08,.28,h))*(.28+2.1*pool)*(1.-smoothstep(.55,1.,abs(aDot.x)))*(1.-aDot.y*aDot.y);
  }
}`;
const DOT_FS = `#version 300 es
precision highp float; in float vAlpha; out vec4 o; uniform vec3 uPath,uSignal; uniform float uEnergy;
void main(){ vec2 q=gl_PointCoord*2.-1.; float d=dot(q,q); if(d>1.)discard; o=vec4(mix(uPath,uSignal,.35)*vAlpha*(1.-d)*uEnergy,1.); }`;

const QUAD_VS = `#version 300 es
out vec2 vUv; void main(){ vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2); vUv=p; gl_Position=vec4(p*2.-1.,0.,1.); }`;
const BLUR_FS = `#version 300 es
precision highp float; in vec2 vUv; out vec4 o; uniform sampler2D uTexture; uniform vec2 uStep;
void main(){ vec3 c=texture(uTexture,vUv).rgb*.25;
  for(int i=0;i<4;i++){ vec2 d=vec2(i==0||i==3?1.:-1.,i<2?1.:-1.); c+=texture(uTexture,vUv+d*uStep).rgb*.125; c+=texture(uTexture,vUv+d*uStep*2.2).rgb*.0625; }
  o=vec4(c,1.); }`;
const COMPOSITE_FS = `#version 300 es
precision highp float; in vec2 vUv; out vec4 o;
uniform sampler2D uScene,uBloomA,uBloomB,uBloomC; uniform vec3 uAura; uniform vec2 uCentre,uResolution; uniform float uRadius,uLevel;
float grain(vec2 p){ return fract(sin(dot(p,vec2(12.9898,78.233)))*43758.5453); }
void main(){
  vec2 p=(vUv*uResolution-uCentre)/uRadius;
  float d=length(p*vec2(.82,1.));
  vec3 back=vec3(.0015,.007,.012);
  back+=uAura*(exp(-d*d*.35)*.5+exp(-d*.95)*.4)*(1.+uLevel*.5);
  back+=uAura*smoothstep(.5,0.,vUv.y)*(.3+.75*exp(-p.x*p.x*.07));
  vec3 c=back+texture(uScene,vUv).rgb;
  c+=texture(uBloomA,vUv).rgb*.46+texture(uBloomB,vUv).rgb*.42+texture(uBloomC,vUv).rgb*.46;
  c=1.-exp(-c*1.45);
  float v=length((vUv-.5)*vec2(1.,.9)); c*=1.-smoothstep(.42,.95,v)*.7;
  o=vec4(c+(grain(gl_FragCoord.xy)-.5)/160.,1.);
}`;

interface Target { framebuffer: WebGLFramebuffer; texture: WebGLTexture; width: number; height: number }

function perspective(fov: number, aspect: number, near: number, far: number): Float32Array {
  const f = 1 / Math.tan(fov / 2);
  return new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, (2 * far * near) / (near - far), 0]);
}

/** Yaw, then pitch, then pushed back from the eye. */
function viewMatrix(yaw: number, pitch: number, scale: number, y: number, distance: number): Float32Array {
  const [cy, sy, cp, sp] = [Math.cos(yaw), Math.sin(yaw), Math.cos(pitch), Math.sin(pitch)];
  return new Float32Array([
    cy * scale, sy * sp * scale, -sy * cp * scale, 0,
    0, cp * scale, sp * scale, 0,
    sy * scale, -cy * sp * scale, cy * cp * scale, 0,
    0, y, -distance, 1,
  ]);
}

export interface CoreFrame {
  state: CoreState;
  /** 0..1, from the microphone or the voice that is speaking. */
  level: number;
  /** Where the brain sits, in CSS pixels. */
  centre: { x: number; y: number };
  radius: number;
}

const DISTANCE = 6;
const FOV = 0.6;

export class CoreRenderer {
  private readonly gl: WebGL2RenderingContext;
  private readonly programs = new Map<string, { program: WebGLProgram; uniforms: Map<string, WebGLUniformLocation | null> }>();
  private readonly surface: { vao: WebGLVertexArrayObject; count: number };
  private readonly paths: { vao: WebGLVertexArrayObject; count: number };
  private readonly shell: { vao: WebGLVertexArrayObject; count: number };
  private readonly floor: { vao: WebGLVertexArrayObject; count: number };
  private readonly empty: WebGLVertexArrayObject;
  private scene: Target | null = null;
  private depth: WebGLRenderbuffer | null = null;
  private bloom: Target[] = [];
  private look: CoreLook = LOOKS.idle;
  private level = 0;
  private yaw = -0.75;
  private flow = 0;
  private born: number | null = null;
  private last = 0;
  private readonly half: boolean;

  constructor(private readonly canvas: HTMLCanvasElement) {
    const gl = canvas.getContext("webgl2", { alpha: false, antialias: false, powerPreference: "high-performance" });
    if (!gl) throw new Error("WebGL2 is unavailable");
    this.gl = gl;
    this.half = gl.getExtension("EXT_color_buffer_float") !== null || gl.getExtension("EXT_color_buffer_half_float") !== null;

    for (const [name, vs, fs] of [
      ["surface", SURFACE_VS, SURFACE_FS], ["path", PATH_VS, PATH_FS], ["dot", DOT_VS, DOT_FS],
      ["blur", QUAD_VS, BLUR_FS], ["composite", QUAD_VS, COMPOSITE_FS],
    ] as const) this.programs.set(name, { program: this.link(vs, fs), uniforms: new Map() });

    const { mesh, paths } = buildBrain();
    this.empty = gl.createVertexArray()!;
    this.surface = { vao: this.vao(() => {
      this.attribute(0, mesh.positions, 3);
      this.attribute(1, mesh.normals, 3);
      this.attribute(2, mesh.ridge, 1);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, mesh.indices, gl.STATIC_DRAW);
    }), count: mesh.indices.length };
    this.paths = { vao: this.vao(() => {
      this.attribute(0, new Float32Array([0, -1, 1, -1, 0, 1, 1, 1]), 2);
      gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
      gl.bufferData(gl.ARRAY_BUFFER, paths.segments, gl.STATIC_DRAW);
      for (const [slot, size, offset] of [[1, 3, 0], [2, 3, 3], [3, 4, 6]]) {
        gl.enableVertexAttribArray(slot);
        gl.vertexAttribPointer(slot, size, gl.FLOAT, false, SEGMENT_STRIDE * 4, offset * 4);
        gl.vertexAttribDivisor(slot, 1);
      }
    }), count: paths.count };
    const shell = buildShell();
    this.shell = { vao: this.vao(() => this.attribute(0, shell, 4)), count: shell.length / 4 };
    const floor = buildFloor();
    this.floor = { vao: this.vao(() => this.attribute(0, floor, 3)), count: floor.length / 3 };
  }

  resize(width: number, height: number, ratio: number) {
    const w = Math.max(1, Math.round(width * ratio)), h = Math.max(1, Math.round(height * ratio));
    if (this.canvas.width === w && this.canvas.height === h && this.scene) return;
    const gl = this.gl;
    this.canvas.width = w;
    this.canvas.height = h;
    for (const target of [this.scene, ...this.bloom]) if (target) { gl.deleteFramebuffer(target.framebuffer); gl.deleteTexture(target.texture); }
    if (this.depth) gl.deleteRenderbuffer(this.depth);
    this.scene = this.target(w, h);
    this.depth = gl.createRenderbuffer();
    gl.bindRenderbuffer(gl.RENDERBUFFER, this.depth);
    gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, w, h);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, this.depth);
    this.bloom = [3, 8, 22].map((d) => this.target(Math.max(1, Math.round(w / d)), Math.max(1, Math.round(h / d))));
  }

  draw(now: number, frame: CoreFrame, still = false) {
    const gl = this.gl;
    if (!this.scene) return;
    const dt = this.last === 0 ? 0.016 : Math.min(0.05, (now - this.last) / 1000);
    this.last = now;
    this.born ??= now;
    const time = still ? 12 : now / 1000;
    const look = LOOKS[frame.state];
    this.look = still ? look : blendLook(this.look, look, 3.2, dt);
    this.level = approach(this.level, frame.level * this.look.response, 14, dt);
    if (!still) {
      this.yaw += this.look.spin * dt;
      this.flow += this.look.speed * dt;
    }

    const { width, height } = this.canvas;
    const ratio = width / Math.max(1, this.canvas.clientWidth);
    const centre = { x: frame.centre.x * ratio, y: height - frame.centre.y * ratio };
    const radius = frame.radius * ratio;
    // World units are brain radii; off-centre projection keeps it round anywhere on screen.
    const projection = perspective(FOV, width / height, 0.1, 40);
    projection[8] = -((centre.x / width) * 2 - 1);
    projection[9] = -((centre.y / height) * 2 - 1);
    const scale = (radius / (height / 2)) * DISTANCE * Math.tan(FOV / 2);
    const age = still ? 1 : Math.min(1, (now - this.born) / 1600);
    const arrive = 1 - (1 - age) ** 4;
    const pulse = still ? 0 : Math.sin(time * 1.15) * 0.012;
    const view = viewMatrix(this.yaw - (1 - arrive) * 1.4, 0.3 + Math.sin(time * 0.21) * 0.06, scale * (0.82 + 0.18 * arrive), 0, DISTANCE);

    const common = (name: string) => {
      const set = this.use(name);
      gl.uniformMatrix4fv(set("uProjection"), false, projection);
      gl.uniformMatrix4fv(set("uView"), false, view);
      gl.uniform1f(set("uTime"), time);
      gl.uniform1f(set("uLevel"), this.level);
      gl.uniform1f(set("uPulse"), pulse);
      gl.uniform3fv(set("uPath"), this.look.path);
      gl.uniform3fv(set("uSignal"), this.look.signal);
      gl.uniform1f(set("uEnergy"), this.look.energy * arrive);
      return set;
    };

    gl.bindFramebuffer(gl.FRAMEBUFFER, this.scene.framebuffer);
    gl.viewport(0, 0, width, height);
    gl.clearColor(0, 0, 0, 1);
    gl.depthMask(true);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);
    gl.disable(gl.BLEND);

    common("surface");
    gl.bindVertexArray(this.surface.vao);
    gl.drawElements(gl.TRIANGLES, this.surface.count, gl.UNSIGNED_INT, 0);

    gl.depthMask(false);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    const path = common("path");
    gl.uniform2f(path("uViewport"), width / 2, height / 2);
    gl.uniform1f(path("uWidth"), Math.max(1.1 * ratio, radius * 0.0085));
    gl.uniform1f(path("uFlow"), this.flow);
    gl.uniform1f(path("uDensity"), this.look.density);
    gl.bindVertexArray(this.paths.vao);
    gl.uniform1f(path("uDim"), 1.35);
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.paths.count);
    // The far side, faintly, so the form reads as glass and not as a painted shell.
    gl.depthFunc(gl.GREATER);
    gl.uniform1f(path("uDim"), 0.16);
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, this.paths.count);
    gl.depthFunc(gl.LEQUAL);

    const dot = common("dot");
    gl.uniform1f(dot("uPixel"), ratio * Math.max(0.7, Math.min(1.25, frame.radius / 190)));
    gl.uniform1f(dot("uShell"), this.look.shell * (0.7 + 0.3 * arrive));
    gl.uniform1f(dot("uMode"), 0);
    gl.bindVertexArray(this.shell.vao);
    gl.drawArrays(gl.POINTS, 0, this.shell.count);
    const ground = perspective(FOV, width / height, 0.1, 40);
    gl.uniformMatrix4fv(dot("uProjection"), false, ground);
    gl.uniformMatrix4fv(dot("uFloorView"), false, viewMatrix(0, 0.16, 1, -1.62, 6));
    gl.uniform1f(dot("uMode"), 1);
    gl.disable(gl.DEPTH_TEST);
    gl.bindVertexArray(this.floor.vao);
    gl.drawArrays(gl.POINTS, 0, this.floor.count);

    gl.disable(gl.BLEND);
    gl.bindVertexArray(this.empty);
    let source = this.scene;
    for (const target of this.bloom) {
      const blur = this.use("blur");
      gl.bindFramebuffer(gl.FRAMEBUFFER, target.framebuffer);
      gl.viewport(0, 0, target.width, target.height);
      this.texture(0, source.texture, blur("uTexture"));
      gl.uniform2f(blur("uStep"), 0.8 / target.width, 0.8 / target.height);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      source = target;
    }
    const out = this.use("composite");
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, width, height);
    this.texture(0, this.scene.texture, out("uScene"));
    this.bloom.forEach((target, i) => this.texture(i + 1, target.texture, out(["uBloomA", "uBloomB", "uBloomC"][i])));
    gl.uniform3fv(out("uAura"), this.look.aura);
    gl.uniform2f(out("uCentre"), centre.x, centre.y);
    gl.uniform2f(out("uResolution"), width, height);
    gl.uniform1f(out("uRadius"), radius);
    gl.uniform1f(out("uLevel"), this.level);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  dispose() {
    this.gl.getExtension("WEBGL_lose_context")?.loseContext();
  }

  // -- plumbing -----------------------------------------------------------

  private link(vs: string, fs: string): WebGLProgram {
    const gl = this.gl;
    const program = gl.createProgram()!;
    for (const [type, source] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]] as const) {
      const shader = gl.createShader(type)!;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS) && !gl.isContextLost()) throw new Error(gl.getShaderInfoLog(shader) ?? "shader");
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(gl.getProgramInfoLog(program) ?? "link");
    return program;
  }

  private use(name: string): (uniform: string) => WebGLUniformLocation | null {
    const entry = this.programs.get(name)!;
    this.gl.useProgram(entry.program);
    return (uniform) => {
      if (!entry.uniforms.has(uniform)) entry.uniforms.set(uniform, this.gl.getUniformLocation(entry.program, uniform));
      return entry.uniforms.get(uniform) ?? null;
    };
  }

  private vao(fill: () => void): WebGLVertexArrayObject {
    const vao = this.gl.createVertexArray()!;
    this.gl.bindVertexArray(vao);
    fill();
    this.gl.bindVertexArray(null);
    return vao;
  }

  private attribute(slot: number, data: Float32Array, size: number) {
    const gl = this.gl;
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(slot);
    gl.vertexAttribPointer(slot, size, gl.FLOAT, false, 0, 0);
  }

  private target(width: number, height: number): Target {
    const gl = this.gl;
    const texture = gl.createTexture()!;
    gl.bindTexture(gl.TEXTURE_2D, texture);
    if (this.half) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, width, height, 0, gl.RGBA, gl.HALF_FLOAT, null);
    else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    for (const key of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, key, gl.LINEAR);
    for (const key of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, key, gl.CLAMP_TO_EDGE);
    const framebuffer = gl.createFramebuffer()!;
    gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    return { framebuffer, texture, width, height };
  }

  private texture(unit: number, texture: WebGLTexture, location: WebGLUniformLocation | null) {
    this.gl.activeTexture(this.gl.TEXTURE0 + unit);
    this.gl.bindTexture(this.gl.TEXTURE_2D, texture);
    this.gl.uniform1i(location, unit);
  }
}
