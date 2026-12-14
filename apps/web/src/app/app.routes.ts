import { inject } from '@angular/core';
import { Routes, Router, CanActivateFn } from '@angular/router';
import { Api } from './core/api';

const authenticated: CanActivateFn = async () => {
  const api = inject(Api),
    router = inject(Router);
  try {
    await api.restoreSession();
  } catch {
    return router.createUrlTree(['/login']);
  }
  return api.session() ? true : router.createUrlTree(['/login']);
};
const administrator: CanActivateFn = async () => {
  const api = inject(Api),
    router = inject(Router);
  try {
    await api.restoreSession();
  } catch {
    return router.createUrlTree(['/login']);
  }
  return api.session()?.role === 'administrator' ? true : router.createUrlTree(['/operator']);
};
export const routes: Routes = [
  {path:'drive/:token',loadComponent:()=>import('./drive/page').then(m=>m.DrivePage),title:'Parking guidance · ParkVision'},
  {
    path: '',
    loadComponent: () => import('./driver/driver').then((m) => m.Driver),
    title: 'Find parking · ParkVision',
  },
  {
    path: 'parking/:parking',
    loadComponent: () => import('./driver/driver').then((m) => m.Driver),
    title: 'Parking plan · ParkVision',
  },
  {
    path: 'login',
    loadComponent: () => import('./auth/login').then((m) => m.Login),
    title: 'Operator sign-in · ParkVision',
  },
  {
    path: 'operator',
    canActivate: [authenticated],
    loadComponent: () => import('./operator/workspace').then((m) => m.Workspace),
    title: 'Operations · ParkVision',
  },
  {
    path: 'admin',
    canActivate: [administrator],
    loadComponent: () => import('./admin/admin').then((m) => m.Admin),
    title: 'Administration · ParkVision',
  },
  {
    path: 'security',
    canActivate: [authenticated],
    loadComponent: () => import('./auth/security').then((m) => m.Security),
    title: 'Account security · ParkVision',
  },
  { path: '**', redirectTo: '' },
];
