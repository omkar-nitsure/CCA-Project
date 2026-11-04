"""
Part 2b - Plot: Speedup vs Number of Threads for PARSEC benchmarks.
Speedup = Time_1_thread / Time_n_threads

Usage:
    python plot_part2b.py --data_dir <path_to_outputs/part2b>
    e.g. python plot_part2b.py --data_dir outputs/part2b

Output:
    part2b_speedup_plot.png
"""

import numpy as np
import matplotlib.pyplot as plt
import os
import re
import argparse


def parse_runtime(filepath):
    """Parse real time in seconds from PARSEC output file."""
    with open(filepath, 'r') as f:
        for line in f:
            line = line.strip()
            if line.startswith('real'):
                # Format: real Xm Y.Zs
                match = re.search(r'(\d+)m([\d.]+)s', line)
                if match:
                    minutes = int(match.group(1))
                    seconds = float(match.group(2))
                    return minutes * 60 + seconds
    return None


def main(data_dir, output_file='part2b_speedup_plot.png'):
    jobs = ['barnes', 'blackscholes', 'canneal', 'freqmine',
            'radix', 'streamcluster', 'vips']
    threads = [1, 2, 4, 8]

    colors = {
        'barnes':        '#2196F3',
        'blackscholes':  '#F44336',
        'canneal':       '#4CAF50',
        'freqmine':      '#FF9800',
        'radix':         '#9C27B0',
        'streamcluster': '#795548',
        'vips':          '#E91E63',
    }

    markers = {
        'barnes':        'o',
        'blackscholes':  's',
        'canneal':       '^',
        'freqmine':      'D',
        'radix':         'v',
        'streamcluster': 'P',
        'vips':          '*',
    }

    plt.rcParams.update({
        'font.family': 'DejaVu Sans',
        'font.size': 12,
        'axes.linewidth': 1.2,
        'grid.linewidth': 0.7,
        'lines.linewidth': 2,
    })

    fig, ax = plt.subplots(figsize=(12, 7))
    fig.patch.set_facecolor('#FAFAFA')
    ax.set_facecolor('#FAFAFA')

    for job in jobs:
        # Get runtime for 1 thread (baseline)
        baseline_path = os.path.join(data_dir, job, '1', 'output.txt')
        baseline_time = parse_runtime(baseline_path)
        if baseline_time is None:
            print(f"Warning: could not parse baseline for {job}")
            continue

        speedups = []
        valid_threads = []
        for t in threads:
            path = os.path.join(data_dir, job, str(t), 'output.txt')
            runtime = parse_runtime(path)
            if runtime is not None:
                speedups.append(baseline_time / runtime)
                valid_threads.append(t)

        ax.plot(
            valid_threads, speedups,
            label=job,
            color=colors[job],
            marker=markers[job],
            markersize=8,
            linewidth=2,
            alpha=0.9,
        )

    # Plot ideal linear speedup for reference
    ax.plot(
        threads, threads,
        label='ideal (linear)',
        color='gray',
        linestyle='--',
        linewidth=1.5,
        alpha=0.6,
    )

    ax.set_xlabel('Number of Threads', fontsize=13, labelpad=10)
    ax.set_ylabel('Speedup (Time₁ / Timeₙ)', fontsize=13, labelpad=10)
    ax.set_title(
        'PARSEC Benchmarks: Speedup vs Number of Threads\n(normalized to single-thread runtime)',
        fontsize=14, fontweight='bold', pad=15
    )

    ax.set_xticks(threads)
    ax.set_xlim(0.5, 8.5)
    ax.set_ylim(0, 9)
    ax.set_yticks(range(0, 10))

    ax.grid(True, which='major', linestyle='--', alpha=0.5, zorder=0)
    ax.legend(
        loc='upper left',
        fontsize=10,
        framealpha=0.9,
        edgecolor='#CCCCCC',
        fancybox=True,
        shadow=True
    )

    ax.text(
        0.98, 0.02,
        'Dashed line = ideal linear speedup',
        transform=ax.transAxes,
        fontsize=9, ha='right', va='bottom', color='gray', style='italic'
    )

    plt.tight_layout()
    plt.savefig(output_file, format='pdf', bbox_inches='tight', facecolor='#FAFAFA')
    print(f"Plot saved to {output_file}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Plot Part 2b speedup results')
    parser.add_argument('--data_dir', type=str, default='../../outputs/part2b',
                        help='Path to directory containing Part 2b output files')
    parser.add_argument('--output', type=str, default='part2b_speedup_plot.pdf',
                        help='Output plot filename')
    args = parser.parse_args()
    main(args.data_dir, args.output)
