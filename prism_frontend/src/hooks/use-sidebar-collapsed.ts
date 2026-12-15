"use client"

import { useCallback, useSyncExternalStore } from "react"

const STORAGE_KEY = "prism-sidebar-collapsed"
const CHANGE_EVENT = "prism-sidebar-collapsed-change"

// 折叠状态存在 localStorage，并用自定义事件让同一页面内的多个实例同步。
function subscribe(onChange: () => void) {
  window.addEventListener(CHANGE_EVENT, onChange)
  window.addEventListener("storage", onChange)
  return () => {
    window.removeEventListener(CHANGE_EVENT, onChange)
    window.removeEventListener("storage", onChange)
  }
}

function read(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) === "1"
  } catch {
    return false // 隐私模式禁用存储时按展开处理
  }
}

/**
 * 主侧边栏的折叠状态。
 *
 * 折叠由用户决定并跨路由、跨刷新保留：以前每次切路由都强制展开，
 * 用户收起后一点导航就被弹回 240px。
 */
export function useSidebarCollapsed() {
  const collapsed = useSyncExternalStore(subscribe, read, () => false)

  const setCollapsed = useCallback((next: boolean) => {
    try {
      localStorage.setItem(STORAGE_KEY, next ? "1" : "0")
    } catch {
      /* 存不下也不影响本次折叠 */
    }
    window.dispatchEvent(new Event(CHANGE_EVENT))
  }, [])

  return { collapsed, setCollapsed }
}