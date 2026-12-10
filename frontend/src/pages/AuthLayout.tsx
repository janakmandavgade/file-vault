import React from 'react';
import { LockClosedIcon } from '@heroicons/react/24/outline';
import { Footer } from '../components/Footer';

export const AuthLayout: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div className="min-h-screen bg-gray-100 flex flex-col justify-center py-12 sm:px-6 lg:px-8">
    <div className="sm:mx-auto sm:w-full sm:max-w-md text-center">
      <LockClosedIcon className="mx-auto h-10 w-10 text-primary-600" />
      <h1 className="mt-4 text-3xl font-bold text-gray-900">File Vault</h1>
      <h2 className="mt-2 text-lg text-gray-600">{title}</h2>
    </div>
    <div className="mt-8 sm:mx-auto sm:w-full sm:max-w-md">
      <div className="bg-white py-8 px-4 shadow sm:rounded-lg sm:px-10">{children}</div>
    </div>
    <div className="mt-8">
      <Footer />
    </div>
  </div>
);

export const inputClass =
  'mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 shadow-sm focus:border-primary-500 focus:outline-none focus:ring-1 focus:ring-primary-500 sm:text-sm';

export const buttonClass =
  'flex w-full justify-center rounded-md bg-primary-700 px-4 py-2 text-sm font-medium text-white shadow-sm hover:bg-primary-800 focus:outline-none focus:ring-2 focus:ring-primary-500 focus:ring-offset-2 disabled:opacity-60';
