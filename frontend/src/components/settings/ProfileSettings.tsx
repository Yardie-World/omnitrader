import { useState } from 'react';
import { Input } from '../ui/Input';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';

export default function ProfileSettings() {
  const [profile, setProfile] = useState({
    full_name: 'John Doe',
    email: 'john@example.com',
    username: 'johndoe',
  });

  return (
    <Card title="Profile Settings">
      <div className="space-y-3">
        <div>
          <label className="text-xs text-gray-400 block mb-1">Full Name</label>
          <Input
            value={profile.full_name}
            onChange={(e) => setProfile({ ...profile, full_name: e.target.value })}
          />
        </div>
        <div>
          <label className="text-xs text-gray-400 block mb-1">Email</label>
          <Input
            type="email"
            value={profile.email}
            onChange={(e) => setProfile({ ...profile, email: e.target.value })}
          />
        </div>
        <div>
          <label className="text-xs text-gray-400 block mb-1">Username</label>
          <Input
            value={profile.username}
            onChange={(e) => setProfile({ ...profile, username: e.target.value })}
            disabled
          />
        </div>
        <Button className="w-full">Update Profile</Button>
      </div>
    </Card>
  );
}