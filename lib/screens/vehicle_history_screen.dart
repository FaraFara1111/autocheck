import 'package:flutter/material.dart';

import '../services/vehicle_store.dart';

class VehicleHistoryScreen extends StatefulWidget {
  const VehicleHistoryScreen({super.key});

  @override
  State<VehicleHistoryScreen> createState() => _VehicleHistoryScreenState();
}

class _VehicleHistoryScreenState extends State<VehicleHistoryScreen>
    with SingleTickerProviderStateMixin {
  late final TabController _tabs;
  List<Map<String, dynamic>> _history = [];
  List<Map<String, dynamic>> _favorites = [];
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _tabs = TabController(length: 2, vsync: this);
    _load();
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final history = await VehicleStore.getHistory();
    final favorites = await VehicleStore.getFavorites();
    if (mounted) {
      setState(() {
        _history = history;
        _favorites = favorites;
        _loading = false;
      });
    }
  }

  String _title(Map<String, dynamic> item) {
    final result = item['result'] is Map ? item['result'] as Map : {};
    final report = result['report'] is Map ? result['report'] as Map : {};
    final vehicle = report['vehicle'] is Map ? report['vehicle'] as Map : {};
    final name = [vehicle['make'], vehicle['model']]
        .where((value) => value != null && value.toString().trim().isNotEmpty)
        .join(' ');
    return name.isEmpty ? 'Автомобиль' : name;
  }

  String _subtitle(Map<String, dynamic> item) {
    final plate = item['plate']?.toString() ?? '';
    final vin = item['vin']?.toString() ?? '';
    final dateValue = item['checked_at'] ?? item['saved_at'];
    DateTime? date;
    if (dateValue != null) date = DateTime.tryParse(dateValue.toString());
    final dateText = date == null
        ? ''
        : '${date.day.toString().padLeft(2, '0')}.${date.month.toString().padLeft(2, '0')}.${date.year}';
    return [if (plate.isNotEmpty) plate, if (vin.isNotEmpty) vin, dateText]
        .where((value) => value.isNotEmpty)
        .join(' • ');
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Мои автомобили'),
        bottom: TabBar(
          controller: _tabs,
          tabs: const [
            Tab(text: 'История'),
            Tab(text: 'Избранное'),
          ],
        ),
        actions: [
          IconButton(
            tooltip: 'Обновить',
            onPressed: _load,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : TabBarView(
              controller: _tabs,
              children: [
                _buildList(_history, isFavoriteList: false),
                _buildList(_favorites, isFavoriteList: true),
              ],
            ),
    );
  }

  Widget _buildList(List<Map<String, dynamic>> items, {required bool isFavoriteList}) {
    if (items.isEmpty) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(isFavoriteList ? Icons.star_border : Icons.history,
                  size: 58, color: Colors.white38),
              const SizedBox(height: 12),
              Text(isFavoriteList
                  ? 'Пока нет избранных автомобилей'
                  : 'История проверок пока пуста'),
              const SizedBox(height: 6),
              const Text(
                'Проверенные автомобили будут появляться здесь.',
                textAlign: TextAlign.center,
                style: TextStyle(color: Colors.white60),
              ),
            ],
          ),
        ),
      );
    }
    return ListView.separated(
      padding: const EdgeInsets.all(14),
      itemCount: items.length,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (context, index) {
        final item = items[index];
        return Card(
          child: ListTile(
            leading: Icon(isFavoriteList ? Icons.star : Icons.directions_car,
                color: Colors.blue),
            title: Text(_title(item)),
            subtitle: Text(_subtitle(item)),
            trailing: isFavoriteList
                ? IconButton(
                    tooltip: 'Убрать из избранного',
                    icon: const Icon(Icons.star, color: Colors.amber),
                    onPressed: () async {
                      await VehicleStore.removeFavorite(item['id'].toString());
                      await _load();
                    },
                  )
                : const Icon(Icons.history),
          ),
        );
      },
    );
  }
}
