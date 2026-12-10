#!/usr/bin/env python3

import logging
import sys
import usb.core

class UsbDeviceMatcher:
	def __init__(self, properties, handler):
		self.properties = properties
		self.handler = handler

	def matches(self, candidate):
		for prop, value in self.properties.items():
			if prop not in candidate.__dict__ or candidate.__dict__[prop] != value:
				return False
		return True

class UsbDeviceFinder:
	SUPPORTED_DEVICES = [
		UsbDeviceMatcher({'idVendor': 0x0A5C, 'idProduct': 0x5832}, lambda device: __import__('cv2').ControlVault2(device)),
		UsbDeviceMatcher({'idVendor': 0x0A5C, 'idProduct': 0x5834}, lambda device: __import__('cv2').ControlVault2(device)),
		UsbDeviceMatcher({'idVendor': 0x0A5C, 'idProduct': 0x5842}, lambda device: __import__('cv3').ControlVault3(device)),
		UsbDeviceMatcher({'idVendor': 0x0A5C, 'idProduct': 0x5843}, lambda device: __import__('cv3').ControlVault3(device)),
		UsbDeviceMatcher({'idVendor': 0x0A5C, 'idProduct': 0x5864}, lambda device: __import__('cv3').ControlVault3(device)),
	]

	@classmethod
	def _dev_matcher(cls, device):
		for matcher in cls.SUPPORTED_DEVICES:
			if matcher.matches(device):
				return True
		return False

	@classmethod
	def _cls_matcher(cls, device):
		for matcher in cls.SUPPORTED_DEVICES:
			if matcher.matches(device):
				return matcher.handler(device)
		raise Exception('Cannot find handler for device {:04X}:{:04X}'.format(dev.idVendor, dev.idProduct))

	@classmethod
	def find(cls):
		logger = logging.getLogger(__name__)
		logger.info('Looking for supported device...')

		device = usb.core.find(custom_match=cls._dev_matcher)
		if device is None:
			raise Exception('Cannot find BCM device - check list of supported devices')
		logger.info('Found {:04X}:{:04X}'.format(device.idVendor, device.idProduct))

		handler = cls._cls_matcher(device)
		logger.info('Handler {} ({})'.format(handler.__class__.__name__, handler.NAME))
		return handler


if __name__ == "__main__":
	if len(sys.argv) < 2:
		print('Usage: {} [on|off|reset|hold]'.format(sys.argv[0]))
		sys.exit(2)

	# 'hold' runs for a long time (e.g. as a service): log state changes only.
	logging.basicConfig(level=logging.INFO if sys.argv[1] == 'hold' else logging.DEBUG)
	logger = logging.getLogger(__name__)

	handler = UsbDeviceFinder.find()
	if sys.argv[1] == 'on':
		logger.info('Turning NFC on...')
		handler.turn_on()
		logger.info('NFC should be turned on now!')
	elif sys.argv[1] == 'off':
		logger.info('Turning NFC off...')
		handler.turn_off()
		logger.info('NFC should be turned off now!')
	elif sys.argv[1] == 'reset':
		logger.info('Resetting device...')
		handler.reset()
		logger.info('NFC device has been reset!')
	elif sys.argv[1] == 'hold':
		if not hasattr(handler, 'keep_on'):
			raise Exception('hold is not supported on {}'.format(handler.NAME))
		logger.info('Turning NFC on and keeping the reader alive...')
		try:
			handler.keep_on()
		except usb.core.USBError as e:
			# The device goes away e.g. on resume from suspend; let the
			# service manager start us again.
			logger.error('Lost the USB device ({}), exiting'.format(e))
			sys.exit(1)
	else:
		raise Exception('Unknown option: {}'.format(sys.argv[1]))
