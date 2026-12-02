import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:latlong2/latlong.dart';

class DeliveryLocationPicker extends StatefulWidget {
  final LatLng initialCenter;
  final LatLng? selectedLocation;

  const DeliveryLocationPicker({
    super.key,
    required this.initialCenter,
    this.selectedLocation,
  });

  @override
  State<DeliveryLocationPicker> createState() =>
      _DeliveryLocationPickerState();
}

class _DeliveryLocationPickerState
    extends State<DeliveryLocationPicker> {
  LatLng? _selected;

  @override
  void initState() {
    super.initState();
    _selected = widget.selectedLocation;
  }

  void _confirm() {
    final selected = _selected;

    if (selected == null) return;

    Navigator.of(context).pop(selected);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Delivery location'),
      ),
      body: Column(
        children: [
          const Padding(
            padding: EdgeInsets.all(16),
            child: Text(
              'Tap the map at your delivery entrance. '
                  'Make sure the pin matches your written delivery address.',
              style: TextStyle(height: 1.5),
            ),
          ),
          Expanded(
            child: FlutterMap(
              options: MapOptions(
                initialCenter: _selected ?? widget.initialCenter,
                initialZoom: 15,
                onTap: (tapPosition, point) {
                  setState(() => _selected = point);
                },
              ),
              children: [
                TileLayer(
                  urlTemplate:
                  'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
                  userAgentPackageName: 'com.example.owner_mobile',
                ),
                if (_selected != null)
                  MarkerLayer(
                    markers: [
                      Marker(
                        point: _selected!,
                        width: 48,
                        height: 48,
                        child: const Icon(
                          Icons.location_on,
                          color: Colors.red,
                          size: 46,
                          semanticLabel: 'Selected delivery location',
                        ),
                      ),
                    ],
                  ),
                const Align(
                  alignment: Alignment.bottomRight,
                  child: ColoredBox(
                    color: Colors.white,
                    child: Padding(
                      padding: EdgeInsets.all(4),
                      child: Text(
                        '© OpenStreetMap contributors',
                        style: TextStyle(fontSize: 11),
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
          SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    _selected == null
                        ? 'Tap the map to select a delivery location.'
                        : 'Selected: '
                        '${_selected!.latitude.toStringAsFixed(6)}, '
                        '${_selected!.longitude.toStringAsFixed(6)}',
                  ),
                  const SizedBox(height: 12),
                  FilledButton.icon(
                    onPressed: _selected == null ? null : _confirm,
                    icon: const Icon(Icons.check),
                    label: const Text('Confirm delivery location'),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}