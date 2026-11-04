import numpy as np
import matplotlib.pyplot as plt
import os
import argparse

def parse_mcperf_file(filepath):
    qps_list = []
    p95_list = []
    with open(filepath, 'r') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#') or line.startswith('Warning') or line.startswith('CPU'):
                continue
            parts = line.split()
            if len(parts) < 17 or parts[0] != 'read':
                continue
            try:
                p95 = float(parts[12])
                qps = float(parts[16])
                p95_list.append(p95)
                qps_list.append(qps)
            except (ValueError, IndexError):
                continue
    return qps_list, p95_list

def load_interference_data(data_dir, name, n_runs=3):
    all_qps = []
    all_p95 = []
    for i in range(1, n_runs + 1):
        filepath = os.path.join(data_dir, f'{name}_{i}.txt')
        qps, p95 = parse_mcperf_file(filepath)
        all_qps.append(qps)
        all_p95.append(p95)
    return all_qps, all_p95

def compute_stats(all_qps, all_p95):
    n_points = min(len(r) for r in all_qps)
    avg_qps = np.mean([[r[i] for i in range(n_points)] for r in all_qps], axis=0)
    avg_p95 = np.mean([[r[i] for i in range(n_points)] for r in all_p95], axis=0)
    std_qps = np.std([[r[i] for i in range(n_points)] for r in all_qps], axis=0)
    std_p95 = np.std([[r[i] for i in range(n_points)] for r in all_p95], axis=0)
    return avg_qps, avg_p95, std_qps, std_p95

def main(data_dir, output_file='part1_plot.pdf', n_runs=3):
    interference_types = ['no_interference','cpu','membw','l1d','l1i','l2','llc']
    labels = {'no_interference':'No Interference','cpu':'ibench-cpu','membw':'ibench-membw','l1d':'ibench-l1d','l1i':'ibench-l1i','l2':'ibench-l2','llc':'ibench-llc'}
    colors = {'no_interference':'blue','cpu':'red','membw':'green','l1d':'orange','l1i':'purple','l2':'brown','llc':'deeppink'}

    fig, ax = plt.subplots(figsize=(12, 7))
    for name in interference_types:
        all_qps, all_p95 = load_interference_data(data_dir, name, n_runs)
        avg_qps, avg_p95, std_qps, std_p95 = compute_stats(all_qps, all_p95)
        ax.errorbar(avg_qps/1000, avg_p95/1000, xerr=std_qps/1000, yerr=std_p95/1000,
                    label=labels[name], color=colors[name], marker='o', markersize=4, linewidth=1.5, capsize=3)

    ax.set_xlabel('Achieved QPS (K QPS)', fontsize=13)
    ax.set_ylabel('95th Percentile Latency (ms)', fontsize=13)
    ax.set_title(f'Memcached Tail Latency vs QPS under Different Interference Types\n(averaged over {n_runs} runs)', fontsize=13)
    ax.set_xlim(0, 80)
    ax.set_ylim(0, 6)
    ax.legend(loc='upper left', fontsize=10)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    plt.savefig(output_file, format='pdf', bbox_inches='tight')
    print(f"Plot saved to {output_file}")

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--data_dir', type=str, default='../../outputs/part1')
    parser.add_argument('--output', type=str, default='part1_plot.pdf')
    parser.add_argument('--runs', type=int, default=3)
    args = parser.parse_args()
    main(args.data_dir, args.output, args.runs)
