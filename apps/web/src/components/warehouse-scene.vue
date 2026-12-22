<template>
  <div class="warehouse">
    <div ref="host" class="warehouse__canvas" aria-label="三维库存示意，可拖动旋转和滚轮缩放；也可使用右侧物料列表选择" />
    <div class="warehouse__tools"><button type="button" @click="resetView">复位视角</button><button type="button" @click="topView">俯视</button></div>
    <p v-if="unavailable" class="warehouse__fallback">当前设备无法显示三维场景，请使用物料列表查看库存。</p>
    <p class="warehouse__caption">拖动旋转 · 滚轮缩放 · 点击色块选中物料<br />按物料生成的空间示意，不代表真实库位</p>
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import type { StockBalanceDto } from '@procure-sync/shared'

/** 场景只消费库存摘要，不自行请求或推断库位。 */
const props = defineProps<{
  /** 当前可视物料列表 */
  stock: StockBalanceDto[]
  /** 与文字列表联动的选中项 */
  selectedId: string
  /** 当前明暗主题，用于同步三维场景、标签和操作按钮 */
  theme: 'light' | 'dark'
}>()
/** 将射线拾取结果交给页面统一处理。 */
const emit = defineEmits<{ select: [id: string] }>()
/** WebGL 挂载元素 */
const host = ref<HTMLDivElement>()
/** 不支持 WebGL 或上下文丢失时显示可操作的替代说明 */
const unavailable = ref(false)
/** 场景对象不进入 Vue 深层代理 */
let scene: THREE.Scene | undefined
/** 透视相机 */
let camera: THREE.PerspectiveCamera | undefined
/** GPU 渲染实例 */
let renderer: THREE.WebGLRenderer | undefined
/** 鼠标与触控轨道控制 */
let controls: OrbitControls | undefined
/** 库存箱使用同一网格批量绘制 */
let boxes: THREE.InstancedMesh | undefined
/** 可重建的货架内容 */
let content: THREE.Group | undefined
/** 地面与网格单独保存，主题切换时无需重建整个场景。 */
let floor: THREE.Mesh<THREE.BoxGeometry, THREE.MeshStandardMaterial> | undefined
/** 网格颜色随深浅主题切换。 */
let grid: THREE.GridHelper | undefined
/** 环境光与方向光用于保持深色场景中的货架层次。 */
let hemisphere: THREE.HemisphereLight | undefined
/** 主方向光 */
let directional: THREE.DirectionalLight | undefined
/** 容器尺寸监听 */
let resizeObserver: ResizeObserver | undefined
/** 按需渲染避免静止页面持续占用 GPU */
let frame = 0
/** 区分点击和拖动操作 */
let pointerStart = { x: 0, y: 0 }
/** 批量实例的索引与物料保持一致 */
let visibleStock: StockBalanceDto[] = []

/** 同一帧的更新合并，页面隐藏时不提交渲染。 */
function invalidate(): void {
  if (frame || document.hidden || unavailable.value) return
  frame = requestAnimationFrame(() => {
    frame = 0
    if (renderer && scene && camera) renderer.render(scene, camera)
  })
}

/** 清理几何体、材质和标签纹理，避免切页后残留显存。 */
function disposeGroup(group: THREE.Object3D): void {
  const geometries = new Set<THREE.BufferGeometry>()
  const materials = new Set<THREE.Material>()
  group.traverse((object) => {
    const drawable = object as THREE.Mesh
    if (drawable.geometry) geometries.add(drawable.geometry)
    if (drawable.material) (Array.isArray(drawable.material) ? drawable.material : [drawable.material]).forEach((material) => materials.add(material))
    if (object instanceof THREE.InstancedMesh) object.dispose()
  })
  geometries.forEach((geometry) => geometry.dispose())
  materials.forEach((material) => {
    const textured = material as THREE.MeshBasicMaterial
    textured.map?.dispose()
    material.dispose()
  })
}

/** 货架标识由业务编码生成，避免依赖外部字体或模型文件。 */
function makeLabel(text: string): THREE.Sprite {
  const canvas = document.createElement('canvas')
  canvas.width = 512; canvas.height = 80
  const context = canvas.getContext('2d')!
  const dark = props.theme === 'dark'
  context.fillStyle = dark ? '#162a31' : '#f7fbfa'; context.fillRect(0, 0, 512, 80)
  context.fillStyle = dark ? '#d3e5e3' : '#285661'; context.font = '32px sans-serif'; context.textAlign = 'center'
  context.fillText(text.slice(0, 22), 256, 52, 490)
  const texture = new THREE.CanvasTexture(canvas)
  texture.colorSpace = THREE.SRGBColorSpace
  const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: texture, depthTest: false }))
  sprite.scale.set(2.8, 0.44, 1)
  return sprite
}

/** 通过实例颜色高亮当前项，保留预警语义。 */
function paintSelection(): void {
  if (!boxes) return
  visibleStock.forEach((item, index) => boxes?.setColorAt(index, new THREE.Color(item.id === props.selectedId ? (props.theme === 'dark' ? '#8ae4d2' : '#245c65') : item.lowStock ? '#e6a143' : '#4cbfa6')))
  if (boxes.instanceColor) boxes.instanceColor.needsUpdate = true
  invalidate()
}

/** 最多展示24种物料；颜色表达风险，形状不暗示不同单位的数量可比较。 */
function rebuild(): void {
  if (!scene) return
  if (content) { scene.remove(content); disposeGroup(content) }
  visibleStock = props.stock.slice(0, 24)
  content = new THREE.Group()
  const geometry = new THREE.BoxGeometry(1, 1, 1)
  const shelfMaterial = new THREE.MeshStandardMaterial({ color: props.theme === 'dark' ? '#456169' : '#9bb2b2', roughness: 0.72, metalness: 0.18 })
  const boxMaterial = new THREE.MeshStandardMaterial({ roughness: 0.4, metalness: 0.15 })
  const racks = new THREE.InstancedMesh(geometry, shelfMaterial, Math.max(visibleStock.length * 7, 1))
  boxes = new THREE.InstancedMesh(geometry, boxMaterial, Math.max(visibleStock.length, 1))
  boxes.count = visibleStock.length; racks.count = visibleStock.length * 7
  const transform = new THREE.Object3D()
  visibleStock.forEach((item, index) => {
    const columnCount = Math.min(visibleStock.length, 4)
    const rowCount = Math.ceil(visibleStock.length / 4)
    const x = (index % 4 - (columnCount - 1) / 2) * 4.2
    const z = (Math.floor(index / 4) - (rowCount - 1) / 2) * 3.5
    for (let post = 0; post < 4; post += 1) {
      transform.position.set(x + (post % 2 ? 1.35 : -1.35), 1.4, z + (post < 2 ? -0.85 : 0.85))
      transform.scale.set(0.1, 2.8, 0.1); transform.updateMatrix()
      racks.setMatrixAt(index * 7 + post, transform.matrix)
    }
    for (let level = 0; level < 3; level += 1) {
      transform.position.set(x, 0.25 + level * 1.2, z); transform.scale.set(2.8, 0.12, 1.9); transform.updateMatrix()
      racks.setMatrixAt(index * 7 + 4 + level, transform.matrix)
    }
    transform.position.set(x, 1.95, z); transform.scale.set(2.2, 0.9, 1.45); transform.updateMatrix()
    boxes!.setMatrixAt(index, transform.matrix)
    const label = makeLabel(item.code); label.position.set(x, 3.05, z); content!.add(label)
  })
  racks.instanceMatrix.needsUpdate = true; boxes.instanceMatrix.needsUpdate = true
  content.add(racks, boxes); scene.add(content)
  paintSelection()
}

/** 替换网格对象并释放旧材质，避免切换主题后残留显存。 */
function replaceGrid(): void {
  if (!scene) return
  if (grid) {
    scene.remove(grid)
    grid.material.dispose()
    grid.geometry.dispose()
  }
  const dark = props.theme === 'dark'
  grid = new THREE.GridHelper(24, 24, dark ? '#41626a' : '#a8c1bd', dark ? '#29444b' : '#d4e2df')
  scene.add(grid)
}

/** 同步场景底色、光照和货架材质，让首页图表与三维视图保持同一主题。 */
function applySceneTheme(): void {
  const dark = props.theme === 'dark'
  floor?.material.color.set(dark ? '#12252b' : '#e4efec')
  hemisphere?.color.set(dark ? '#9bc7d0' : '#ffffff')
  hemisphere?.groundColor.set(dark ? '#15272c' : '#dbe8e5')
  if (hemisphere) hemisphere.intensity = dark ? 2.2 : 3.4
  directional?.color.set(dark ? '#bfe6df' : '#e3f5f0')
  if (directional) directional.intensity = dark ? 2.5 : 3.2
  replaceGrid()
  invalidate()
}

/** 复位视角覆盖当前物料分布。 */
function resetView(): void {
  camera?.position.set(14, 13, 17)
  controls?.target.set(0, 0.8, 0); controls?.update(); invalidate()
}

/** 一键俯视便于密集物料选择。 */
function topView(): void {
  camera?.position.set(0, 24, 0.1)
  controls?.target.set(0, 0, 0); controls?.update(); invalidate()
}

/** 容器缩放时同步相机与画布实际尺寸。 */
function resize(): void {
  if (!host.value || !camera || !renderer) return
  const { clientWidth: width, clientHeight: height } = host.value
  if (!width || !height) return
  camera.aspect = width / height; camera.updateProjectionMatrix(); renderer.setSize(width, height); invalidate()
}

/** 保存按下坐标，拖动不会误选物料。 */
function pointerDown(event: PointerEvent): void { pointerStart = { x: event.clientX, y: event.clientY } }

/** 只对库存实例拾取，不让网格、标签和货架拦截点击。 */
function pointerUp(event: PointerEvent): void {
  if (!renderer || !camera || !boxes || Math.hypot(event.clientX - pointerStart.x, event.clientY - pointerStart.y) > 5) return
  const bounds = renderer.domElement.getBoundingClientRect()
  const pointer = new THREE.Vector2((event.clientX - bounds.left) / bounds.width * 2 - 1, -(event.clientY - bounds.top) / bounds.height * 2 + 1)
  const raycaster = new THREE.Raycaster(); raycaster.setFromCamera(pointer, camera)
  const hit = raycaster.intersectObject(boxes)[0]
  if (hit?.instanceId !== undefined && visibleStock[hit.instanceId]) emit('select', visibleStock[hit.instanceId].id)
}

/** 丢失上下文时停止渲染并提供文字替代。 */
function contextLost(event: Event): void { event.preventDefault(); unavailable.value = true }

onMounted(() => {
  try {
    if (!host.value) return
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
    renderer.setPixelRatio(Math.min(devicePixelRatio, 1.8))
    renderer.setClearColor('#071c2c', 0)
    host.value.appendChild(renderer.domElement)
    scene = new THREE.Scene()
    camera = new THREE.PerspectiveCamera(42, 1, 0.1, 120)
    hemisphere = new THREE.HemisphereLight('#ffffff', '#dbe8e5', 3.4); scene.add(hemisphere)
    directional = new THREE.DirectionalLight('#e3f5f0', 3.2); directional.position.set(8, 14, 10); scene.add(directional)
    floor = new THREE.Mesh(new THREE.BoxGeometry(23, 0.15, 24), new THREE.MeshStandardMaterial({ color: '#e4efec', roughness: 0.82, metalness: 0.05 }))
    floor.position.y = -0.15; scene.add(floor)
    replaceGrid()
    applySceneTheme()
    controls = new OrbitControls(camera, renderer.domElement)
    controls.minDistance = 7; controls.maxDistance = 38; controls.maxPolarAngle = Math.PI / 2.1
    controls.addEventListener('change', invalidate)
    renderer.domElement.addEventListener('pointerdown', pointerDown)
    renderer.domElement.addEventListener('pointerup', pointerUp)
    renderer.domElement.addEventListener('webglcontextlost', contextLost)
    document.addEventListener('visibilitychange', invalidate)
    resizeObserver = new ResizeObserver(resize); resizeObserver.observe(host.value)
    rebuild(); resetView(); resize()
  } catch { unavailable.value = true }
})
watch(() => props.stock, rebuild)
watch(() => props.selectedId, paintSelection)
watch(() => props.theme, () => { applySceneTheme(); rebuild() })
onBeforeUnmount(() => {
  cancelAnimationFrame(frame); resizeObserver?.disconnect(); controls?.dispose()
  document.removeEventListener('visibilitychange', invalidate)
  renderer?.domElement.removeEventListener('pointerdown', pointerDown)
  renderer?.domElement.removeEventListener('pointerup', pointerUp)
  renderer?.domElement.removeEventListener('webglcontextlost', contextLost)
  if (scene) disposeGroup(scene)
  renderer?.dispose(); renderer?.forceContextLoss(); renderer?.domElement.remove()
})
</script>

<style scoped>
.warehouse { position: relative; height: 100%; min-width: 0; min-height: 150px; background: radial-gradient(ellipse at 50% 62%, #f7fbfa, #e6f1ef 76%); border: 1px solid #dde8e5; border-radius: 11px; overflow: hidden; }
.warehouse__canvas { width: 100%; height: 100%; touch-action: none; }
.warehouse__tools { position: absolute; top: 14px; left: 14px; display: flex; gap: 8px; }
button { padding: 6px 10px; border: 1px solid #d8e4e1; border-radius: 7px; color: #48626a; background: rgba(255,255,255,.92); font-size: 10px; cursor: pointer; }
button:hover { border-color: #a9cec6; color: #177d6e; }
button:focus-visible { outline: 2px solid #50bda9; }
.warehouse__caption { position: absolute; bottom: 8px; left: 14px; color: #72858a; font-size: 9px; line-height: 1.55; pointer-events: none; }
.warehouse__fallback { position: absolute; inset: 30% 10%; color: #40565d; text-align: center; }
:global(html[data-theme='dark'] .warehouse) { border-color: var(--ps-line); background: radial-gradient(ellipse at 50% 62%, #172b31, #0f1f24 76%); }
:global(html[data-theme='dark'] .warehouse button) { border-color: var(--ps-line); color: var(--ps-text); background: color-mix(in srgb, var(--ps-surface) 92%, transparent); }
:global(html[data-theme='dark'] .warehouse button:hover) { border-color: var(--ps-mint-strong); color: var(--ps-mint-strong); }
:global(html[data-theme='dark'] .warehouse__caption) { color: var(--ps-muted); }
:global(html[data-theme='dark'] .warehouse__fallback) { color: var(--ps-text); }
</style>
