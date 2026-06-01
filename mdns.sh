# Browse for the service
dns-sd -B _foil._tcp 
# Once you see the service name, resolve it to get host/port
dns-sd -L "Foil Server" _foil._tcp
 