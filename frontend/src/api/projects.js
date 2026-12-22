import request from '@/utils/api'
import { invalidateUiProjectOptionsOnSuccess } from '@/api/ui_automation'

export function getProjectCenter(params) {
  return request({ url: '/projects/center/', method: 'get', params })
}

export function createProjectCenter(data) {
  return request({ url: '/projects/center/', method: 'post', data }).then(invalidateUiProjectOptionsOnSuccess)
}

export function updateProjectCenter(id, data) {
  return request({ url: `/projects/center/${id}/`, method: 'patch', data }).then(invalidateUiProjectOptionsOnSuccess)
}

export function deleteProjectCenter(id) {
  return request({ url: `/projects/center/${id}/`, method: 'delete' }).then(invalidateUiProjectOptionsOnSuccess)
}

export function getProjectMembers(id) {
  return request({ url: `/projects/${id}/members/`, method: 'get' })
}

export function addProjectMember(id, data) {
  return request({ url: `/projects/${id}/members/add/`, method: 'post', data }).then(invalidateUiProjectOptionsOnSuccess)
}

export function removeProjectMember(id, memberId) {
  return request({ url: `/projects/${id}/members/${memberId}/`, method: 'delete' }).then(invalidateUiProjectOptionsOnSuccess)
}
