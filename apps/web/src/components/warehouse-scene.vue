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
  context.fillStyle = '#092536'; context.fillRect(0, 0, 512, 80)
  context.fillStyle = '#c3eee7'; context.font = '32px sans-serif'; context.textAlign = 'center'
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
  visibleStock.forEach((item, index) => boxes?.setColorAt(index, new THREE.Color(item.id === props.selectedId ? '#e9f7ff' : item.lowStock ? '#ffb454' : '#54d8b8')))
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
  const shelfMaterial = new THREE.MeshStandardMaterial({ color: '#2f5268', roughness: 0.65, metalness: 0.45 })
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
    scene.add(new THREE.HemisphereLight('#d0fff0', '#17344d', 3))
    const light = new THREE.DirectionalLight('#c5e6ff', 3); light.position.set(8, 14, 10); scene.add(light)
    const floor = new THREE.Mesh(new THREE.BoxGeometry(23, 0.15, 24), new THREE.MeshStandardMaterial({ color: '#102f42', roughness: 0.7, metalness: 0.2 }))
    floor.position.y = -0.15; scene.add(floor)
    scene.add(new THREE.GridHelper(24, 24, '#34687b', '#1b4256'))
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
.warehouse { position: relative; height: 440px; min-width: 0; background: radial-gradient(ellipse at 50% 60%, #163d50, #081b2b 75%); border-radius: 14px; overflow: hidden; }
.warehouse__canvas { width: 100%; height: 100%; touch-action: none; }
.warehouse__tools { position: absolute; top: 14px; left: 14px; display: flex; gap: 8px; }
button { background: #15364b; color: #c6e4ec; border: 1px solid #305065; padding: 7px 12px; border-radius: 6px; cursor: pointer; }
button:focus-visible { outline: 2px solid #7fe4c8; }
.warehouse__caption { position: absolute; bottom: 8px; left: 16px; color: #9ab9c8; font-size: 11px; line-height: 1.8; pointer-events: none; }
.warehouse__fallback { position: absolute; inset: 30% 10%; color: #e4f4fc; text-align: center; }
@media (max-width: 760px) { .warehouse { height: 330px; } }
</style>
