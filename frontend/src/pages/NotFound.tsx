import { Link } from 'react-router-dom';

export default function NotFound() {
  return (
    <div className="flex flex-col items-center justify-center h-full">
      <h1 className="text-4xl font-bold text-gray-400">404</h1>
      <p className="text-gray-500">Page not found</p>
      <Link to="/" className="text-accent hover:underline mt-4">Go home</Link>
    </div>
  );
}