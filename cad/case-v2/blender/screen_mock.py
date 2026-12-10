"""Mock screen image for renders only (not the real app UI)."""
import matplotlib; matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
fig = plt.figure(figsize=(12.8, 7.2), dpi=100)
ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 1280); ax.set_ylim(0, 720); ax.axis('off')
fig.patch.set_facecolor('#0d0f12')
ax.add_patch(FancyBboxPatch((0, 0), 1280, 720, boxstyle='square', fc='#0d0f12', ec='none'))
def card(x, y, w, h, c='#1b1f26'):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle='round,pad=0,rounding_size=28', fc=c, ec='none'))
ax.text(60, 640, '14:32', color='white', fontsize=64, fontweight='bold', va='center')
ax.text(64, 575, 'Tuesday 10 November', color='#9aa3ad', fontsize=20, va='center')
card(60, 70, 560, 420); ax.text(100, 440, 'Focus', color='#9aa3ad', fontsize=20)
ax.text(100, 330, '42 min', color='white', fontsize=56, fontweight='bold')
ax.add_patch(FancyBboxPatch((100, 150), 480, 22, boxstyle='round,pad=0,rounding_size=11', fc='#2a303a', ec='none'))
ax.add_patch(FancyBboxPatch((100, 150), 330, 22, boxstyle='round,pad=0,rounding_size=11', fc='#ff6a2b', ec='none'))
ax.text(100, 100, 'Next: DESE71003 report, 16:00', color='#9aa3ad', fontsize=16)
card(660, 290, 560, 200); ax.text(700, 440, 'Desk lamp', color='#9aa3ad', fontsize=20)
ax.text(700, 340, '3720 K  ·  68%', color='white', fontsize=34, fontweight='bold')
card(660, 70, 560, 190); ax.text(700, 210, 'Presence', color='#9aa3ad', fontsize=20)
ax.add_patch(plt.Circle((720, 130), 14, color='#3ddc84')); ax.text(750, 118, 'At desk, still', color='white', fontsize=26)
fig.savefig('screen.png', facecolor=fig.get_facecolor()); print('screen.png')
