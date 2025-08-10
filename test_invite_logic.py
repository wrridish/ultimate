#!/usr/bin/env python3
"""
Test script to verify invite tracking logic including sync functionality
This simulates the scenarios described by the user
"""
import asyncio
import sqlite3
import os
from database import Database

async def test_invite_scenarios():
    """Test various invite tracking scenarios"""
    
    # Create test database
    db = Database("test_invites.db")
    await db.create_tables()
    
    guild_id = 123456789
    inviter_id = 111111111
    member_id = 222222222
    
    print("=== Testing Invite Tracking Scenarios ===\n")
    
    # Scenario 1: Fresh invite (should show: joined=1, left=0, fake=0, net=1)
    print("Scenario 1: Fresh member joins via invite")
    await db.add_invite(inviter_id, guild_id, member_id)
    stats = await db.get_user_invites(inviter_id, guild_id)
    print(f"Stats after join: {stats}")
    expected = {'total': 1, 'left': 0, 'fake': 0, 'bonus': 0, 'claimed': 0, 'net': 1}
    assert stats == expected, f"Expected {expected}, got {stats}"
    print("✓ Fresh invite tracking works correctly\n")
    
    # Scenario 2: Member leaves (should show: joined=1, left=1, fake=0, net=0)
    print("Scenario 2: Member leaves server")
    await db.handle_member_leave(guild_id, member_id)
    stats = await db.get_user_invites(inviter_id, guild_id)
    print(f"Stats after leave: {stats}")
    expected = {'total': 1, 'left': 1, 'fake': 0, 'bonus': 0, 'claimed': 0, 'net': 0}
    assert stats == expected, f"Expected {expected}, got {stats}"
    print("✓ Member leave tracking works correctly\n")
    
    # Scenario 3: Same member rejoins (should show: joined=2, left=1, fake=0, net=1)
    print("Scenario 3: Same member rejoins via same inviter")
    
    # Check if previously invited (should be True)
    was_prev_invited = await db.check_previous_invite_relationship(guild_id, inviter_id, member_id)
    print(f"Was previously invited: {was_prev_invited}")
    assert was_prev_invited == True, "Should detect previous invite relationship"
    
    # Add as regular invite (rejoiner logic)
    await db.add_invite(inviter_id, guild_id, member_id)
    stats = await db.get_user_invites(inviter_id, guild_id)
    print(f"Stats after rejoin: {stats}")
    expected = {'total': 2, 'left': 1, 'fake': 0, 'bonus': 0, 'claimed': 0, 'net': 1}
    assert stats == expected, f"Expected {expected}, got {stats}"
    print("✓ Rejoiner tracking works correctly\n")
    
    # Scenario 4: Self-invite (should go to fake invites)
    print("Scenario 4: Self-invite (same person invites themselves)")
    self_inviter_id = 333333333
    await db.add_fake_invite(self_inviter_id, guild_id, self_inviter_id)  # Self invite
    stats = await db.get_user_invites(self_inviter_id, guild_id)
    print(f"Stats for self-inviter: {stats}")
    expected = {'total': 0, 'left': 0, 'fake': 1, 'bonus': 0, 'claimed': 0, 'net': -1}
    assert stats == expected, f"Expected {expected}, got {stats}"
    print("✓ Self-invite tracking works correctly\n")
    
    # Scenario 5: Historical sync with realistic left tracking
    print("Scenario 5: Syncing historical invites with left tracking")
    
    # Create fresh test database for sync test
    db_sync = Database("test_sync.db")
    await db_sync.create_tables()
    
    # Simulate historical invite data (like what Discord API would return)
    historical_invite_data = {
        'abc123': {'inviter_id': 555555555, 'uses': 50, 'max_uses': 0},
        'def456': {'inviter_id': 666666666, 'uses': 25, 'max_uses': 0},
        'ghi789': {'inviter_id': 777777777, 'uses': 8, 'max_uses': 0}
    }
    
    # Sync historical data
    await db_sync.sync_historical_invites(guild_id, historical_invite_data)
    
    # Check results - should have realistic left counts now
    for invite_code, data in historical_invite_data.items():
        inviter_id = data['inviter_id']
        stats = await db_sync.get_user_invites(inviter_id, guild_id)
        print(f"Historical sync - Inviter {inviter_id}: {stats}")
        
        # Verify that total invites match Discord uses
        assert stats['total'] == data['uses'], f"Total should be {data['uses']}, got {stats['total']}"
        
        # Verify that left count is realistic (should be > 0 for historical data)
        assert stats['left'] > 0, f"Left count should be > 0 for historical data, got {stats['left']}"
        assert stats['left'] < stats['total'], f"Left count should be less than total, got left={stats['left']}, total={stats['total']}"
        
        # Net should be positive but less than total
        assert stats['net'] > 0, f"Net should be positive, got {stats['net']}"
        assert stats['net'] < stats['total'], f"Net should be less than total due to lefts, got net={stats['net']}, total={stats['total']}"
    
    print("✓ Historical sync with left tracking works correctly\n")
    
    print("=== All invite tracking scenarios passed! ===")
    
    # Clean up test databases
    os.remove("test_invites.db")
    os.remove("test_sync.db")

if __name__ == "__main__":
    asyncio.run(test_invite_scenarios())